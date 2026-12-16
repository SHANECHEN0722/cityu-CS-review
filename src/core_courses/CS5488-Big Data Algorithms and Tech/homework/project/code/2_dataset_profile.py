"""
第 2 步：NYC 311 数据集画像。

目的：
1. 统计当前数据集的规模、月份分布和字段结构；
2. 统计字段缺失率、取值数量和主要类别；
3. 发现日期、坐标、状态和处理时长方面的数据质量信号；
4. 为第 3 步数据清洗提供依据。

说明：
- 本步骤只分析数据，不修改原始数据，也不执行清洗。
- 脚本读取 1_download.py 已经下载完成的月度 JSONL.GZ 文件。
- .part.gz 表示仍未下载完成，会被忽略。
- 默认假设所有完整的 nyc311_YYYY-MM.jsonl.gz 文件共同构成完整数据集；
  下载完成后重新运行即可得到全量画像。
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import math
import re

from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from field_schema import SELECTED_FIELDS


# ============================================================
# 1. 路径和画像参数
# ============================================================

DATA_ROOT = Path("NYC311_Data")
DOWNLOAD_MODE = "2025"

INPUT_DIR = DATA_ROOT / DOWNLOAD_MODE
OUTPUT_DIR = DATA_ROOT / "profile" / DOWNLOAD_MODE

INPUT_FILE_PATTERN = re.compile(
    r"^nyc311_(?P<month>\d{4}-\d{2})\.jsonl\.gz$"
)

# 每个字段最多记录多少个不同取值。
# 超过上限后标记为 truncated，避免高基数字段占用大量内存。
MAX_UNIQUE_VALUES = 20_000

# 每个分类字段最多保留多少个不同取值用于频率统计。
MAX_TOP_VALUE_CARDINALITY = 50_000
TOP_N = 20

DATE_FIELDS = {
    "created_date",
    "closed_date",
    "due_date",
    "resolution_action_updated_date",
}

NUMERIC_FIELDS = {
    "latitude",
    "longitude",
    "x_coordinate_state_plane",
    "y_coordinate_state_plane",
}

# 这些字段不保存完整的不同取值集合，只需要频率或数值范围。
SKIP_UNIQUE_TRACKING = {
    "unique_key",
    "created_date",
    "closed_date",
    "due_date",
    "resolution_action_updated_date",
    "latitude",
    "longitude",
    "x_coordinate_state_plane",
    "y_coordinate_state_plane",
    "location",
}

# 对这些字段统计高频值，为分类图、热力图和文本分析提供依据。
TOP_VALUE_FIELDS = {
    "agency",
    "agency_name",
    "complaint_type",
    "descriptor",
    "descriptor_2",
    "location_type",
    "incident_zip",
    "status",
    "community_board",
    "borough",
    "open_data_channel_type",
    "resolution_description",
    "facility_type",
    "vehicle_type",
}


# 官方数据页当前列出的 44 个字段。
# 即使某个字段在现有记录中暂时完全缺失，也会保留在画像结果里。
KNOWN_API_FIELDS = (
    "unique_key",
    "created_date",
    "closed_date",
    "agency",
    "agency_name",
    "complaint_type",
    "descriptor",
    "descriptor_2",
    "location_type",
    "incident_zip",
    "incident_address",
    "street_name",
    "cross_street_1",
    "cross_street_2",
    "intersection_street_1",
    "intersection_street_2",
    "address_type",
    "city",
    "landmark",
    "facility_type",
    "status",
    "due_date",
    "resolution_description",
    "resolution_action_updated_date",
    "community_board",
    "council_district",
    "police_precinct",
    "bbl",
    "borough",
    "x_coordinate_state_plane",
    "y_coordinate_state_plane",
    "open_data_channel_type",
    "park_facility_name",
    "park_borough",
    "vehicle_type",
    "taxi_company_borough",
    "taxi_pick_up_location",
    "bridge_highway_name",
    "bridge_highway_direction",
    "road_ramp",
    "bridge_highway_segment",
    "latitude",
    "longitude",
    "location",
)


# ============================================================
# 2. 基础辅助函数
# ============================================================

def parse_timestamp(value: Any) -> datetime | None:
    """解析 Socrata Floating Timestamp，失败时返回 None。"""

    if not isinstance(value, str) or not value.strip():
        return None

    normalized = value.strip().replace("Z", "+00:00")

    try:
        return datetime.fromisoformat(normalized)
    except ValueError:
        return None


def parse_number(value: Any) -> float | None:
    """把 Socrata 中以字符串或数字返回的数值统一转成 float。"""

    if value is None or isinstance(value, bool):
        return None

    try:
        number = float(value)
    except (TypeError, ValueError):
        return None

    if not math.isfinite(number):
        return None

    return number


def canonical_value(value: Any) -> str:
    """把任意 JSON 值转换成可统计的稳定字符串。"""

    if isinstance(value, str):
        return value

    if isinstance(value, (int, float, bool)):
        return str(value)

    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def get_json_type(value: Any) -> str:
    """返回适合在画像报告中显示的 JSON 类型。"""

    if value is None:
        return "null"

    if isinstance(value, bool):
        return "boolean"

    if isinstance(value, int):
        return "integer"

    if isinstance(value, float):
        return "number"

    if isinstance(value, str):
        return "text"

    if isinstance(value, list):
        return "array"

    if isinstance(value, dict):
        return "object"

    return type(value).__name__


def percent(part: int | float, total: int | float) -> float:
    """安全计算百分比。"""

    if not total:
        return 0.0

    return part / total * 100


# ============================================================
# 3. HyperLogLog：估算 unique_key 的不同取值数量
# ============================================================

class HyperLogLog:
    """
    使用固定约 16 KB 的内存估算不同 unique_key 的数量。

    完整保存数百万个 unique_key 会占用大量内存，因此这里使用
    HyperLogLog 做近似计数。报告中会明确标记为“估算值”。
    """

    def __init__(self, precision: int = 14):

        if not 4 <= precision <= 18:
            raise ValueError("HyperLogLog precision 必须在 4 到 18 之间")

        self.precision = precision
        self.register_count = 1 << precision
        self.registers = bytearray(self.register_count)
        self.remaining_bits = 64 - precision

    def add(self, value: Any) -> None:

        encoded = canonical_value(value).encode("utf-8")

        digest = hashlib.blake2b(
            encoded,
            digest_size=8,
        ).digest()

        hashed = int.from_bytes(digest, byteorder="big")

        index = hashed >> self.remaining_bits
        remainder = hashed & ((1 << self.remaining_bits) - 1)

        rank = self.remaining_bits - remainder.bit_length() + 1
        rank = max(1, rank)

        if rank > self.registers[index]:
            self.registers[index] = rank

    def estimate(self) -> int:

        alpha = 0.7213 / (1.0 + 1.079 / self.register_count)

        harmonic_sum = sum(
            2.0 ** (-register)
            for register in self.registers
        )

        estimate = (
            alpha
            * self.register_count
            * self.register_count
            / harmonic_sum
        )

        zero_count = self.registers.count(0)

        if estimate <= 2.5 * self.register_count and zero_count:
            estimate = self.register_count * math.log(
                self.register_count / zero_count
            )

        two_to_64 = 2.0**64

        if estimate > two_to_64 / 30:
            estimate = -two_to_64 * math.log(
                1.0 - estimate / two_to_64
            )

        return int(round(estimate))


# ============================================================
# 4. 单字段统计
# ============================================================

@dataclass
class FieldStats:
    """保存一个字段在全部记录上的流式统计结果。"""

    name: str
    is_date: bool = False
    is_numeric: bool = False
    collect_top_values: bool = False
    track_unique_values: bool = True

    present_count: int = 0
    null_count: int = 0
    empty_string_count: int = 0
    valid_value_count: int = 0

    value_types: Counter = field(default_factory=Counter)

    unique_values: set[str] = field(default_factory=set)
    unique_count_truncated: bool = False

    top_values: Counter = field(default_factory=Counter)
    top_values_truncated: bool = False

    numeric_count: int = 0
    numeric_sum: float = 0.0
    numeric_min: float | None = None
    numeric_max: float | None = None
    invalid_numeric_count: int = 0

    date_count: int = 0
    date_min: datetime | None = None
    date_max: datetime | None = None
    invalid_date_count: int = 0

    min_string_length: int | None = None
    max_string_length: int | None = None

    def observe(self, value: Any) -> None:

        self.present_count += 1
        self.value_types[get_json_type(value)] += 1

        if value is None:
            self.null_count += 1
            return

        if isinstance(value, str) and value == "":
            self.empty_string_count += 1
            return

        self.valid_value_count += 1

        if isinstance(value, str):
            length = len(value)

            if self.min_string_length is None:
                self.min_string_length = length
            else:
                self.min_string_length = min(
                    self.min_string_length,
                    length,
                )

            if self.max_string_length is None:
                self.max_string_length = length
            else:
                self.max_string_length = max(
                    self.max_string_length,
                    length,
                )

        canonical = canonical_value(value)

        if self.track_unique_values:
            if not self.unique_count_truncated:
                self.unique_values.add(canonical)

                if len(self.unique_values) >= MAX_UNIQUE_VALUES:
                    self.unique_count_truncated = True
                    self.unique_values.clear()

        if self.collect_top_values:
            if canonical in self.top_values:
                self.top_values[canonical] += 1
            elif len(self.top_values) < MAX_TOP_VALUE_CARDINALITY:
                self.top_values[canonical] = 1
            else:
                self.top_values_truncated = True

        if self.is_date:
            parsed_date = parse_timestamp(value)

            if parsed_date is None:
                self.invalid_date_count += 1
            else:
                self.date_count += 1

                if self.date_min is None or parsed_date < self.date_min:
                    self.date_min = parsed_date

                if self.date_max is None or parsed_date > self.date_max:
                    self.date_max = parsed_date

        if self.is_numeric:
            parsed_number = parse_number(value)

            if parsed_number is None:
                self.invalid_numeric_count += 1
            else:
                self.numeric_count += 1
                self.numeric_sum += parsed_number

                if self.numeric_min is None:
                    self.numeric_min = parsed_number
                else:
                    self.numeric_min = min(
                        self.numeric_min,
                        parsed_number,
                    )

                if self.numeric_max is None:
                    self.numeric_max = parsed_number
                else:
                    self.numeric_max = max(
                        self.numeric_max,
                        parsed_number,
                    )

    def build_summary(
        self,
        total_rows: int,
        unique_count_override: int | None = None,
    ) -> dict[str, Any]:

        missing_count = total_rows - self.valid_value_count

        if unique_count_override is not None:
            unique_count = unique_count_override
            unique_count_truncated = False
            unique_count_approximate = True
        elif self.unique_count_truncated:
            unique_count = MAX_UNIQUE_VALUES
            unique_count_truncated = True
            unique_count_approximate = False
        else:
            unique_count = len(self.unique_values)
            unique_count_truncated = False
            unique_count_approximate = False

        numeric_mean = None

        if self.numeric_count:
            numeric_mean = self.numeric_sum / self.numeric_count

        return {
            "field": self.name,
            "present_count": self.present_count,
            "present_rate": percent(
                self.present_count,
                total_rows,
            ),
            "valid_value_count": self.valid_value_count,
            "valid_rate": percent(
                self.valid_value_count,
                total_rows,
            ),
            "missing_count": missing_count,
            "missing_rate": percent(
                missing_count,
                total_rows,
            ),
            "null_count": self.null_count,
            "empty_string_count": self.empty_string_count,
            "unique_count": unique_count,
            "unique_count_approximate": unique_count_approximate,
            "unique_count_truncated": unique_count_truncated,
            "value_types": dict(self.value_types),
            "numeric_count": self.numeric_count,
            "numeric_mean": numeric_mean,
            "numeric_min": self.numeric_min,
            "numeric_max": self.numeric_max,
            "invalid_numeric_count": self.invalid_numeric_count,
            "date_count": self.date_count,
            "date_min": (
                self.date_min.isoformat()
                if self.date_min
                else None
            ),
            "date_max": (
                self.date_max.isoformat()
                if self.date_max
                else None
            ),
            "invalid_date_count": self.invalid_date_count,
            "min_string_length": self.min_string_length,
            "max_string_length": self.max_string_length,
            "top_values_truncated": self.top_values_truncated,
        }


# ============================================================
# 5. 全数据集画像
# ============================================================

class DatasetProfiler:

    def __init__(self):

        self.total_rows = 0
        self.profile_date = date.today()
        self.snapshot_limit = self.profile_date + timedelta(days=1)

        self.field_stats: dict[str, FieldStats] = {
            field_name: self._create_field_stats(field_name)
            for field_name in KNOWN_API_FIELDS
        }

        self.unique_key_hll = HyperLogLog()
        self.observed_fields: set[str] = set()
        self.unexpected_fields: set[str] = set()
        self.monthly_files: list[dict[str, Any]] = []
        self.created_month_counts: Counter = Counter()

        self.quality_checks: Counter = Counter()

    @staticmethod
    def _create_field_stats(field_name: str) -> FieldStats:

        return FieldStats(
            name=field_name,
            is_date=field_name in DATE_FIELDS,
            is_numeric=field_name in NUMERIC_FIELDS,
            collect_top_values=field_name in TOP_VALUE_FIELDS,
            track_unique_values=field_name not in SKIP_UNIQUE_TRACKING,
        )

    def _get_field_stats(self, field_name: str) -> FieldStats:

        if field_name not in self.field_stats:
            self.field_stats[field_name] = self._create_field_stats(
                field_name
            )

            if field_name not in KNOWN_API_FIELDS:
                self.unexpected_fields.add(field_name)

        return self.field_stats[field_name]

    def _check_record_quality(self, record: dict[str, Any]) -> None:

        created_raw = record.get("created_date")
        closed_raw = record.get("closed_date")
        updated_raw = record.get("resolution_action_updated_date")

        created = parse_timestamp(created_raw)
        closed = parse_timestamp(closed_raw)
        updated = parse_timestamp(updated_raw)

        if created_raw is None or created_raw == "":
            self.quality_checks["created_date_missing"] += 1
        elif created is None:
            self.quality_checks["created_date_invalid"] += 1

        if closed_raw is None or closed_raw == "":
            self.quality_checks["closed_date_missing"] += 1
        elif closed is None:
            self.quality_checks["closed_date_invalid"] += 1

        if updated_raw is None or updated_raw == "":
            self.quality_checks[
                "resolution_update_date_missing"
            ] += 1
        elif updated is None:
            self.quality_checks[
                "resolution_update_date_invalid"
            ] += 1

        if created and closed:
            if closed < created:
                self.quality_checks[
                    "closed_date_before_created_date"
                ] += 1
            else:
                self.quality_checks[
                    "valid_created_to_closed_pair"
                ] += 1

        if created and updated and updated < created:
            self.quality_checks[
                "resolution_update_before_created"
            ] += 1

        if created and created.date() > self.snapshot_limit:
            self.quality_checks["created_date_in_future"] += 1

        status = str(record.get("status", "")).strip().lower()

        if status == "closed" and not closed_raw:
            self.quality_checks[
                "closed_status_without_closed_date"
            ] += 1

        if status and status != "closed" and closed_raw:
            self.quality_checks[
                "non_closed_status_with_closed_date"
            ] += 1

        latitude = parse_number(record.get("latitude"))
        longitude = parse_number(record.get("longitude"))
        latitude_exists = record.get("latitude") not in (None, "")
        longitude_exists = record.get("longitude") not in (None, "")

        if not latitude_exists and not longitude_exists:
            self.quality_checks["coordinates_missing_both"] += 1
        elif not latitude_exists or not longitude_exists:
            self.quality_checks["coordinates_missing_one"] += 1
        elif latitude is None or longitude is None:
            self.quality_checks["coordinates_invalid_type"] += 1
        elif not (
            40.4 <= latitude <= 41.0
            and -74.3 <= longitude <= -73.6
        ):
            self.quality_checks["coordinates_outside_nyc_range"] += 1
        else:
            self.quality_checks["coordinates_valid"] += 1

        zip_code = record.get("incident_zip")

        if isinstance(zip_code, str) and zip_code.strip():
            if not re.fullmatch(r"\d{5}", zip_code.strip()):
                self.quality_checks[
                    "incident_zip_invalid_format"
                ] += 1

    def process_file(
        self,
        input_file: Path,
        expected_month: str,
    ) -> dict[str, Any]:

        file_rows = 0
        file_created_min: datetime | None = None
        file_created_max: datetime | None = None
        file_fields: set[str] = set()

        with gzip.open(
            input_file,
            "rt",
            encoding="utf-8",
        ) as handle:

            for line_number, line in enumerate(handle, start=1):

                if not line.strip():
                    continue

                try:
                    record = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ValueError(
                        f"{input_file} 第 {line_number} 行不是有效 JSON"
                    ) from exc

                if not isinstance(record, dict):
                    raise ValueError(
                        f"{input_file} 第 {line_number} 行不是 JSON 对象"
                    )

                file_rows += 1
                self.total_rows += 1
                self.observed_fields.update(record.keys())
                file_fields.update(record.keys())

                for field_name, value in record.items():
                    self._get_field_stats(field_name).observe(value)

                unique_key = record.get("unique_key")

                if unique_key not in (None, ""):
                    self.unique_key_hll.add(unique_key)
                else:
                    self.quality_checks[
                        "unique_key_missing"
                    ] += 1

                created = parse_timestamp(record.get("created_date"))

                if created:
                    self.created_month_counts[
                        created.strftime("%Y-%m")
                    ] += 1

                    if (
                        file_created_min is None
                        or created < file_created_min
                    ):
                        file_created_min = created

                    if (
                        file_created_max is None
                        or created > file_created_max
                    ):
                        file_created_max = created

                self._check_record_quality(record)

        summary = {
            "month": expected_month,
            "file": str(input_file),
            "compressed_bytes": input_file.stat().st_size,
            "records": file_rows,
            "fields_in_file": len(file_fields),
            "created_date_min": (
                file_created_min.isoformat()
                if file_created_min
                else None
            ),
            "created_date_max": (
                file_created_max.isoformat()
                if file_created_max
                else None
            ),
        }

        self.monthly_files.append(summary)

        return summary

    def build_profile(self) -> dict[str, Any]:

        all_fields = list(KNOWN_API_FIELDS)

        all_fields.extend(
            sorted(
                set(self.field_stats)
                - set(KNOWN_API_FIELDS)
            )
        )

        unique_key_estimate = self.unique_key_hll.estimate()

        field_profile = [
            self.field_stats[field_name].build_summary(
                self.total_rows,
                unique_count_override=(
                    unique_key_estimate
                    if field_name == "unique_key"
                    else None
                ),
            )
            for field_name in all_fields
        ]

        top_values = {}

        for field_name in sorted(TOP_VALUE_FIELDS):
            stats = self.field_stats.get(field_name)

            if stats is None:
                continue

            top_values[field_name] = [
                {
                    "value": value,
                    "count": count,
                    "rate": percent(count, self.total_rows),
                }
                for value, count in stats.top_values.most_common(TOP_N)
            ]

        estimated_duplicate_count = max(
            0,
            self.total_rows - unique_key_estimate,
        )

        created_stats = self.field_stats["created_date"]

        quality_checks = {
            **dict(self.quality_checks),
            "unique_key_estimated_distinct": unique_key_estimate,
            "unique_key_estimated_duplicate_records": (
                estimated_duplicate_count
            ),
            "unique_key_estimate_is_approximate": True,
            "created_date_min": (
                created_stats.date_min.isoformat()
                if created_stats.date_min
                else None
            ),
            "created_date_max": (
                created_stats.date_max.isoformat()
                if created_stats.date_max
                else None
            ),
        }

        return {
            "metadata": {
                "step": 2,
                "purpose": "dataset profiling and data quality assessment",
                "download_mode": DOWNLOAD_MODE,
                "input_dir": str(INPUT_DIR.resolve()),
                "output_dir": str(OUTPUT_DIR.resolve()),
                "profile_generated_at": datetime.now().astimezone().isoformat(
                    timespec="seconds"
                ),
                "profile_date": self.profile_date.isoformat(),
                "complete_dataset_assumption": True,
                "partial_files_ignored": True,
            },
            "dataset_overview": {
                "complete_month_files": len(self.monthly_files),
                "total_records": self.total_rows,
                "official_field_count": len(KNOWN_API_FIELDS),
                "observed_field_count": len(self.observed_fields),
                "field_profile_count": len(self.field_stats),
                "unexpected_fields": sorted(self.unexpected_fields),
                "project_selected_field_count": len(SELECTED_FIELDS),
                "compressed_size_bytes": sum(
                    item["compressed_bytes"]
                    for item in self.monthly_files
                ),
            },
            "monthly_files": self.monthly_files,
            "created_month_counts": dict(
                sorted(self.created_month_counts.items())
            ),
            "field_profile": field_profile,
            "top_values": top_values,
            "quality_checks": quality_checks,
        }


# ============================================================
# 6. 输出文件
# ============================================================

def write_text_atomic(path: Path, content: str) -> None:

    temp_path = path.with_name(path.name + ".tmp")
    temp_path.write_text(content, encoding="utf-8")
    temp_path.replace(path)


def write_csv_atomic(
    path: Path,
    fieldnames: list[str],
    rows: list[dict[str, Any]],
) -> None:

    buffer = io.StringIO()
    writer = csv.DictWriter(
        buffer,
        fieldnames=fieldnames,
        extrasaction="ignore",
    )
    writer.writeheader()
    writer.writerows(rows)

    write_text_atomic(path, buffer.getvalue())


def markdown_escape(value: Any, max_length: int = 120) -> str:

    text = str(value)
    text = text.replace("|", "\\|")
    text = text.replace("\r", " ")
    text = text.replace("\n", " ")

    if len(text) > max_length:
        text = text[: max_length - 3] + "..."

    return text


def format_bytes(size: int | float) -> str:

    value = float(size)

    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.2f} {unit}"

        value /= 1024

    return f"{value:.2f} TB"


def render_markdown_report(profile: dict[str, Any]) -> str:

    overview = profile["dataset_overview"]
    quality = profile["quality_checks"]
    field_profile = profile["field_profile"]

    lines = [
        "# NYC 311 数据集画像报告",
        "",
        "> 本报告仅分析数据，不修改原始数据，也不执行清洗。",
        "> 当前配置假设所有完整的月度 JSONL.GZ 文件构成完整数据集。",
        "",
        "## 数据集概况",
        "",
        f"- 完整月份文件数：{overview['complete_month_files']}",
        f"- 总记录数：{overview['total_records']:,}",
        f"- 官方字段数：{overview['official_field_count']}",
        f"- 实际观察到的字段数：{overview['observed_field_count']}",
        f"- 字段画像条目数：{overview['field_profile_count']}",
        f"- 压缩数据大小："
        f"{format_bytes(overview['compressed_size_bytes'])}",
        f"- 数据快照日期：{profile['metadata']['profile_date']}",
        "",
    ]

    unexpected_fields = overview["unexpected_fields"]

    if unexpected_fields:
        lines.append(
            "- 未在官方字段表中发现的新字段："
            + ", ".join(unexpected_fields)
        )
        lines.append("")

    lines.extend(
        [
            "## 月度文件",
            "",
            "| 月份 | 文件记录数 | 压缩大小 | 实际创建时间范围 | 文件内字段数 |",
            "|---|---:|---:|---|---:|",
        ]
    )

    for item in profile["monthly_files"]:
        date_range = (
            f"{item['created_date_min'] or '-'} 至 "
            f"{item['created_date_max'] or '-'}"
        )

        lines.append(
            f"| {item['month']} "
            f"| {item['records']:,} "
            f"| {format_bytes(item['compressed_bytes'])} "
            f"| {date_range} "
            f"| {item['fields_in_file']} |"
        )

    lines.extend(
        [
            "",
            "## 按创建时间统计的月份分布",
            "",
            "| 创建月份 | 请求数量 | 占比 |",
            "|---|---:|---:|",
        ]
    )

    for month, count in profile["created_month_counts"].items():
        lines.append(
            f"| {month} "
            f"| {count:,} "
            f"| {percent(count, overview['total_records']):.2f}% |"
        )

    lines.extend(
        [
            "",
            "## 字段画像",
            "",
            "`缺失率` 包含字段未出现、值为 null 和空字符串的情况。",
            "",
            "| 字段 | 有效值比例 | 缺失率 | 不同取值数 | 主要类型 | 最小/最大或长度 |",
            "|---|---:|---:|---:|---|---|",
        ]
    )

    for item in field_profile:
        types = ", ".join(
            f"{name}:{count}"
            for name, count in sorted(
                item["value_types"].items(),
                key=lambda pair: -pair[1],
            )[:3]
        )

        if item["date_min"] or item["date_max"]:
            range_text = (
                f"{item['date_min'] or '-'} 至 "
                f"{item['date_max'] or '-'}"
            )
        elif item["numeric_count"]:
            range_text = (
                f"{item['numeric_min']:.6g} 至 "
                f"{item['numeric_max']:.6g}"
            )
        elif item["min_string_length"] is not None:
            range_text = (
                f"长度 {item['min_string_length']}-"
                f"{item['max_string_length']}"
            )
        else:
            range_text = "-"

        unique_text = f"{item['unique_count']:,}"

        if item["unique_count_approximate"]:
            unique_text += "（估算）"
        elif item["unique_count_truncated"]:
            unique_text += "+"

        lines.append(
            f"| `{item['field']}` "
            f"| {item['valid_rate']:.2f}% "
            f"| {item['missing_rate']:.2f}% "
            f"| {unique_text} "
            f"| {types or '-'} "
            f"| {markdown_escape(range_text)} |"
        )

    lines.extend(
        [
            "",
            "## 主要分类取值",
            "",
            "以下结果来自未清洗原始数据，仅用于判断类别数量和展示方式。",
            "",
        ]
    )

    for field_name, values in profile["top_values"].items():
        if not values:
            continue

        lines.extend(
            [
                f"### `{field_name}`",
                "",
                "| 排名 | 取值 | 数量 | 占比 |",
                "|---:|---|---:|---:|",
            ]
        )

        for index, item in enumerate(values[:10], start=1):
            lines.append(
                f"| {index} "
                f"| {markdown_escape(item['value'])} "
                f"| {item['count']:,} "
                f"| {item['rate']:.2f}% |"
            )

        lines.append("")

    lines.extend(
        [
            "## 数据质量信号",
            "",
            "本部分只记录问题，不执行修复。",
            "",
        ]
    )

    quality_labels = {
        "created_date_missing": "创建时间缺失",
        "created_date_invalid": "创建时间无法解析",
        "closed_date_missing": "关闭时间缺失",
        "closed_date_invalid": "关闭时间无法解析",
        "resolution_update_date_missing": "最后更新时间缺失",
        "resolution_update_date_invalid": "最后更新时间无法解析",
        "valid_created_to_closed_pair": "创建与关闭时间均有效",
        "closed_date_before_created_date": "关闭时间早于创建时间",
        "resolution_update_before_created": "更新时间早于创建时间",
        "created_date_in_future": "创建时间晚于当前日期",
        "closed_status_without_closed_date": "状态为 Closed 但关闭时间缺失",
        "non_closed_status_with_closed_date": "状态不是 Closed 但有关闭时间",
        "unique_key_missing": "unique_key 缺失",
        "unique_key_estimated_distinct": "unique_key 估算不同值数量",
        "unique_key_estimated_duplicate_records": "unique_key 估算重复记录数",
        "coordinates_missing_both": "经纬度同时缺失",
        "coordinates_missing_one": "经纬度仅缺失一个",
        "coordinates_invalid_type": "经纬度无法解析",
        "coordinates_outside_nyc_range": "经纬度超出纽约范围",
        "coordinates_valid": "经纬度有效",
        "incident_zip_invalid_format": "ZIP Code 格式异常",
    }

    for key, label in quality_labels.items():
        if key in quality:
            lines.append(
                f"- {label}：{quality[key]:,}"
            )

    lines.append("")

    return "\n".join(lines)


def write_profile_outputs(profile: dict[str, Any]) -> None:

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    write_text_atomic(
        OUTPUT_DIR / "dataset_profile.json",
        json.dumps(
            profile,
            ensure_ascii=False,
            indent=2,
        ),
    )

    write_text_atomic(
        OUTPUT_DIR / "dataset_profile.md",
        render_markdown_report(profile),
    )

    field_rows = []

    for item in profile["field_profile"]:
        field_rows.append(
            {
                **item,
                "value_types": json.dumps(
                    item["value_types"],
                    ensure_ascii=False,
                    sort_keys=True,
                ),
            }
        )

    write_csv_atomic(
        OUTPUT_DIR / "field_profile.csv",
        [
            "field",
            "present_count",
            "present_rate",
            "valid_value_count",
            "valid_rate",
            "missing_count",
            "missing_rate",
            "null_count",
            "empty_string_count",
            "unique_count",
            "unique_count_approximate",
            "unique_count_truncated",
            "value_types",
            "numeric_count",
            "numeric_mean",
            "numeric_min",
            "numeric_max",
            "invalid_numeric_count",
            "date_count",
            "date_min",
            "date_max",
            "invalid_date_count",
            "min_string_length",
            "max_string_length",
            "top_values_truncated",
        ],
        field_rows,
    )

    write_csv_atomic(
        OUTPUT_DIR / "monthly_summary.csv",
        [
            "month",
            "file",
            "compressed_bytes",
            "records",
            "fields_in_file",
            "created_date_min",
            "created_date_max",
        ],
        profile["monthly_files"],
    )

    write_csv_atomic(
        OUTPUT_DIR / "created_month_summary.csv",
        [
            "created_month",
            "records",
            "rate_percent",
        ],
        [
            {
                "created_month": month,
                "records": count,
                "rate_percent": percent(
                    count,
                    profile["dataset_overview"]["total_records"],
                ),
            }
            for month, count in profile["created_month_counts"].items()
        ],
    )

    write_text_atomic(
        OUTPUT_DIR / "top_values.json",
        json.dumps(
            profile["top_values"],
            ensure_ascii=False,
            indent=2,
        ),
    )


# ============================================================
# 7. 主程序
# ============================================================

def discover_input_files() -> list[tuple[Path, str]]:

    if not INPUT_DIR.exists():
        raise FileNotFoundError(
            f"输入目录不存在：{INPUT_DIR.resolve()}"
        )

    files = []

    for path in sorted(INPUT_DIR.iterdir()):
        if not path.is_file():
            continue

        match = INPUT_FILE_PATTERN.match(path.name)

        if match:
            files.append((path, match.group("month")))

    if not files:
        raise FileNotFoundError(
            f"在 {INPUT_DIR.resolve()} 中没有找到完整月度 JSONL.GZ 文件"
        )

    return files


def main():

    input_files = discover_input_files()
    ignored_part_files = sorted(
        INPUT_DIR.glob("*.part.gz")
    )

    print("=" * 68)
    print("NYC 311 第 2 步：数据集画像")
    print("=" * 68)
    print(f"输入目录：{INPUT_DIR.resolve()}")
    print(f"输出目录：{OUTPUT_DIR.resolve()}")
    print(f"完整月份文件：{len(input_files)}")

    if ignored_part_files:
        print(f"忽略未完成文件：{len(ignored_part_files)}")

    profiler = DatasetProfiler()

    for input_file, expected_month in input_files:
        print(f"[分析] {expected_month}", end="", flush=True)

        summary = profiler.process_file(
            input_file,
            expected_month,
        )

        print(f"：{summary['records']:,} 条")

    profile = profiler.build_profile()
    write_profile_outputs(profile)

    overview = profile["dataset_overview"]

    print("\n" + "=" * 68)
    print("数据集画像完成")
    print("=" * 68)
    print(f"总记录数：{overview['total_records']:,}")
    print(f"观察字段数：{overview['observed_field_count']}")
    print(f"压缩数据量："
          f"{format_bytes(overview['compressed_size_bytes'])}")
    print(f"画像报告：{(OUTPUT_DIR / 'dataset_profile.md').resolve()}")


if __name__ == "__main__":
    main()
