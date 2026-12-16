"""Write NYC 311 efficiency analysis tables and a readable report."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from efficiency_config import (
    AGENCY_COMPLAINT_GROUP,
    AGENCY_GROUP,
    BACKLOG_AGENCY_GROUP,
    BACKLOG_BOROUGH_GROUP,
    BACKLOG_BIN_LABELS,
    BACKLOG_COMPLAINT_GROUP,
    BACKLOG_GROUPS,
    BOROUGH_GROUP,
    COMPLAINT_GROUP,
    DESCRIPTOR_GROUP,
    EFFICIENCY_GROUPS,
    EfficiencyConfig,
)


RESULT_FILE_NAMES = (
    "data_quality_summary.json",
    "completed_duration_summary.csv",
    "completed_duration_bins.csv",
    "efficiency_by_complaint_type.csv",
    "efficiency_by_descriptor.csv",
    "efficiency_by_borough.csv",
    "efficiency_by_agency.csv",
    "efficiency_by_agency_and_complaint.csv",
    "backlog_summary.csv",
    "backlog_age_buckets.csv",
    "backlog_by_complaint_type.csv",
    "backlog_by_borough.csv",
    "backlog_by_agency.csv",
    "backlog_by_created_month.csv",
    "status_consistency_summary.csv",
    "analysis_manifest.json",
    "analysis_report.md",
    "analysis_report_en.md",
)


def _to_jsonable(value: Any) -> Any:
    """Convert NumPy and pandas scalar values into JSON-safe values."""

    if isinstance(value, dict):
        return {
            str(key): _to_jsonable(item)
            for key, item in value.items()
        }

    if isinstance(value, (list, tuple)):
        return [_to_jsonable(item) for item in value]

    if hasattr(value, "item"):
        try:
            return value.item()
        except (ValueError, AttributeError):
            pass

    if isinstance(value, Path):
        return str(value)

    return value


def _write_json_atomic(path: Path, data: dict[str, Any]) -> None:

    temp_path = path.with_name(path.name + ".tmp")
    temp_path.write_text(
        json.dumps(
            _to_jsonable(data),
            ensure_ascii=False,
            indent=2,
            allow_nan=False,
        ),
        encoding="utf-8",
    )
    temp_path.replace(path)


def _write_dataframe_atomic(
    path: Path,
    dataframe: pd.DataFrame,
) -> None:

    temp_path = path.with_name(path.name + ".tmp")

    dataframe.to_csv(
        temp_path,
        index=False,
        encoding="utf-8-sig",
    )

    temp_path.replace(path)


def _write_text_atomic(path: Path, content: str) -> None:

    temp_path = path.with_name(path.name + ".tmp")
    temp_path.write_text(content, encoding="utf-8")
    temp_path.replace(path)


def _format_number(value: Any, digits: int = 2) -> str:

    if value is None or pd.isna(value):
        return "-"

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"{value:,.{digits}f}"

    return str(value)


def _format_pct(value: Any) -> str:

    if value is None or pd.isna(value):
        return "-"

    return f"{float(value):.2f}%"


def _available_quantile_column(
    dataframe: pd.DataFrame,
    expected: str,
) -> str | None:

    return expected if expected in dataframe.columns else None


def _markdown_table(
    headers: list[str],
    rows: list[list[str]],
) -> list[str]:

    lines = [
        "| " + " | ".join(headers) + " |",
        "|" + "|".join(["---"] * len(headers)) + "|",
    ]

    for row in rows:
        escaped = [
            str(value).replace("|", "\\|").replace("\n", " ")
            for value in row
        ]
        lines.append("| " + " | ".join(escaped) + " |")

    return lines


def build_backlog_age_buckets(
    overall_backlog: dict[str, Any],
) -> pd.DataFrame:

    rows = []

    for label in BACKLOG_BIN_LABELS:
        count_key = f"age_bucket_{label}"
        rate_key = f"age_bucket_{label}_pct"

        rows.append(
            {
                "age_bucket": label,
                "pending_candidates": overall_backlog.get(
                    count_key,
                    0,
                ),
                "share_of_pending_pct": overall_backlog.get(
                    rate_key,
                    None,
                ),
            }
        )

    return pd.DataFrame(rows)


def build_status_consistency_table(
    data_quality: dict[str, Any],
) -> pd.DataFrame:

    definitions = (
        (
            "closed_status_without_closed_date",
            "status is Closed but closed_date is missing",
        ),
        (
            "non_closed_status_with_closed_date",
            "status is not Closed but closed_date exists",
        ),
        (
            "missing_status_with_closed_date",
            "status is missing but closed_date exists",
        ),
        (
            "closed_before_created",
            "closed_date is earlier than created_date",
        ),
        (
            "closed_date_without_duration",
            "closed_date exists but resolution_hours is missing",
        ),
        (
            "negative_duration",
            "resolution_hours is negative",
        ),
        (
            "created_after_snapshot_cutoff",
            "created_date is later than the analysis cutoff",
        ),
    )

    return pd.DataFrame(
        [
            {
                "check": key,
                "description": description,
                "records": data_quality.get(key, 0),
            }
            for key, description in definitions
        ]
    )


def _sort_group_table(
    dataframe: pd.DataFrame,
    ascending: bool = False,
) -> pd.DataFrame:

    if dataframe.empty:
        return dataframe

    return dataframe.sort_values(
        by=["total_requests", "pending_candidates"],
        ascending=[ascending, ascending],
        kind="stable",
    ).reset_index(drop=True)


def _top_rows(
    dataframe: pd.DataFrame,
    sort_column: str,
    count: int = 10,
    ascending: bool = False,
    require_sufficient: bool = False,
) -> pd.DataFrame:

    if dataframe.empty:
        return dataframe

    result = dataframe.copy()

    if require_sufficient and "sample_sufficient" in result.columns:
        result = result.loc[result["sample_sufficient"]]

    if sort_column not in result.columns:
        return result.head(count)

    return result.sort_values(
        sort_column,
        ascending=ascending,
        na_position="last",
    ).head(count)


def render_markdown_report(
    results: dict[str, Any],
    config: EfficiencyConfig,
    input_rows: int,
    elapsed_seconds: float,
) -> str:

    overall = results["overall"]
    overall_backlog = results["overall_backlog"]
    quality = results["data_quality"]
    efficiency_groups = results["efficiency_groups"]

    lines = [
        "# NYC 311 政府处理效率分析报告",
        "",
        "> 本报告只分析 Direction 4 Resolution Analysis 数据。",
        "> 未关闭状态按 `closed_date` 是否缺失判断，不直接用 `status` 代替。",
        "",
        "## 1. 数据与口径",
        "",
        f"- 输入目录：`{config.input_dir.resolve()}`",
        f"- 输出目录：`{config.output_dir.resolve()}`",
        f"- 数据快照日期：`{config.snapshot_date.isoformat()}`",
        (
            "- 快照截止时间（不包含）："
            f"`{quality['snapshot_cutoff_exclusive']}`"
        ),
        f"- Direction 4 记录数：{input_rows:,}",
        f"- 扫描批次数：{quality.get('batch_count', 0):,}",
        f"- 分析耗时：{elapsed_seconds:.2f} 秒",
        "",
        "统计定义：",
        "",
        "- 已完成请求：存在合法 `closed_date`、存在 `resolution_hours`，"
        "且处理时长不小于 0。",
        "- 待处理候选：`created_date` 有效且 `closed_date` 缺失。",
        "- 完成率：已完成请求数 / Direction 4 请求总数。",
        "- 1/7/30 天关闭率：只使用在快照截止时间前已经拥有"
        "对应观察天数的请求作为分母。",
        "",
        "## 2. 任务一：已完成请求的解决时长",
        "",
    ]

    task_one_rows = [
        ["已完成请求", f"{overall['completed_requests']:,}"],
        ["待处理候选", f"{overall['pending_candidates']:,}"],
        ["完成率", _format_pct(overall["completion_rate_pct"])],
        ["平均时长（小时）", _format_number(overall["duration_mean_hours"])],
        ["标准差（小时）", _format_number(overall["duration_std_hours"])],
        ["最短时长（小时）", _format_number(overall["duration_min_hours"])],
        ["最长时长（小时）", _format_number(overall["duration_max_hours"])],
        ["中位数 p50（小时）", _format_number(overall.get("p50_hours"))],
        ["p75（小时）", _format_number(overall.get("p75_hours"))],
        ["p90（小时）", _format_number(overall.get("p90_hours"))],
        ["p95（小时）", _format_number(overall.get("p95_hours"))],
    ]

    for days in config.close_windows_days:
        task_one_rows.append(
            [
                f"{days} 天内关闭率",
                (
                    f"{int(overall[f'closed_within_{days}d_requests']):,}"
                    " / "
                    f"{int(overall[f'eligible_{days}d_requests']):,}"
                    " = "
                    f"{_format_pct(overall[f'closed_within_{days}d_rate_pct'])}"
                ),
            ]
        )

    lines.extend(
        _markdown_table(
            ["指标", "结果"],
            task_one_rows,
        )
    )
    lines.extend(
        [
            "",
            "### 处理时长分布",
            "",
        ]
    )

    bin_rows = [
        [
            row["duration_bin"],
            f"{int(row['completed_requests']):,}",
            _format_pct(row["share_of_completed_pct"]),
        ]
        for _, row in results["duration_bins"].iterrows()
    ]

    lines.extend(
        _markdown_table(
            ["时长区间", "已完成请求", "占已完成请求比例"],
            bin_rows,
        )
    )

    complaint = _sort_group_table(
        efficiency_groups[COMPLAINT_GROUP.name]
    )
    complaint_sufficient = complaint.loc[
        complaint.get(
            "sample_sufficient",
            pd.Series(False, index=complaint.index),
        )
    ]

    lines.extend(
        [
            "",
            "## 3. 任务二：不同投诉类型的解决效率",
            "",
            "完整结果见 `efficiency_by_complaint_type.csv` 和 "
            "`efficiency_by_descriptor.csv`。",
            "",
            "### 请求量最大的投诉类型",
            "",
        ]
    )

    lines.extend(
        _markdown_table(
            [
                "投诉类型",
                "请求数",
                "完成率",
                "中位时长",
                "P90 时长",
            ],
            [
                [
                    row["complaint_type"],
                    f"{int(row['total_requests']):,}",
                    _format_pct(row.get("completion_rate_pct")),
                    _format_number(row.get("p50_hours")),
                    _format_number(row.get("p90_hours")),
                ]
                for _, row in _top_rows(
                    complaint,
                    "total_requests",
                    count=10,
                ).iterrows()
            ],
        )
    )

    lines.extend(
        [
            "",
            "### P90 处理时长最长的投诉类型",
            "",
            "只展示已完成请求数达到最小样本阈值的类型。",
            "",
        ]
    )

    lines.extend(
        _markdown_table(
            [
                "投诉类型",
                "已完成样本",
                "中位时长",
                "P90 时长",
                "30 天关闭率",
            ],
            [
                [
                    row["complaint_type"],
                    f"{int(row['completed_requests']):,}",
                    _format_number(row.get("p50_hours")),
                    _format_number(row.get("p90_hours")),
                    _format_pct(
                        row.get("closed_within_30d_rate_pct")
                    ),
                ]
                for _, row in _top_rows(
                    complaint_sufficient,
                    "p90_hours",
                    count=10,
                    ascending=False,
                ).iterrows()
            ],
        )
    )

    complaint_by_completion = complaint.loc[
        complaint["total_requests"] >= config.min_group_size
    ].sort_values(
        "completion_rate_pct",
        ascending=True,
        na_position="last",
    )

    lines.extend(
        [
            "",
            "### 完成率最低的投诉类型",
            "",
            "只展示总请求数达到最小样本阈值的类型。",
            "",
        ]
    )

    lines.extend(
        _markdown_table(
            [
                "投诉类型",
                "请求数",
                "完成率",
                "待处理数",
                "中位时长",
            ],
            [
                [
                    row["complaint_type"],
                    f"{int(row['total_requests']):,}",
                    _format_pct(row.get("completion_rate_pct")),
                    f"{int(row['pending_candidates']):,}",
                    _format_number(row.get("p50_hours")),
                ]
                for _, row in complaint_by_completion.head(10).iterrows()
            ],
        )
    )

    borough = _sort_group_table(
        efficiency_groups[BOROUGH_GROUP.name]
    )
    agency = _sort_group_table(
        efficiency_groups[AGENCY_GROUP.name]
    )

    lines.extend(
        [
            "",
            "## 4. 任务三：不同 Borough 和 Agency 的解决效率",
            "",
            "### Borough",
            "",
        ]
    )

    lines.extend(
        _markdown_table(
            [
                "Borough",
                "请求数",
                "完成率",
                "中位时长",
                "P90 时长",
                "待处理数",
            ],
            [
                [
                    row["borough_clean"],
                    f"{int(row['total_requests']):,}",
                    _format_pct(row.get("completion_rate_pct")),
                    _format_number(row.get("p50_hours")),
                    _format_number(row.get("p90_hours")),
                    f"{int(row['pending_candidates']):,}",
                ]
                for _, row in borough.head(10).iterrows()
            ],
        )
    )

    lines.extend(
        [
            "",
            "### 工作量最大的 Agency",
            "",
        ]
    )

    lines.extend(
        _markdown_table(
            [
                "Agency",
                "请求数",
                "完成率",
                "中位时长",
                "P90 时长",
                "待处理数",
            ],
            [
                [
                    row.get("agency_name", row["agency"]),
                    f"{int(row['total_requests']):,}",
                    _format_pct(row.get("completion_rate_pct")),
                    _format_number(row.get("p50_hours")),
                    _format_number(row.get("p90_hours")),
                    f"{int(row['pending_candidates']):,}",
                ]
                for _, row in _top_rows(
                    agency,
                    "total_requests",
                    count=10,
                ).iterrows()
            ],
        )
    )

    agency_sufficient = agency.loc[
        agency.get(
            "sample_sufficient",
            pd.Series(False, index=agency.index),
        )
    ]

    lines.extend(
        [
            "",
            "### P90 处理时长最长的 Agency",
            "",
            "只展示已完成请求数达到最小样本阈值的机构。",
            "",
        ]
    )

    lines.extend(
        _markdown_table(
            [
                "Agency",
                "已完成样本",
                "中位时长",
                "P90 时长",
                "30 天关闭率",
            ],
            [
                [
                    row.get("agency_name", row["agency"]),
                    f"{int(row['completed_requests']):,}",
                    _format_number(row.get("p50_hours")),
                    _format_number(row.get("p90_hours")),
                    _format_pct(
                        row.get("closed_within_30d_rate_pct")
                    ),
                ]
                for _, row in _top_rows(
                    agency_sufficient,
                    "p90_hours",
                    count=10,
                    ascending=False,
                ).iterrows()
            ],
        )
    )

    agency_by_completion = agency.loc[
        agency["total_requests"] >= config.min_group_size
    ].sort_values(
        "completion_rate_pct",
        ascending=True,
        na_position="last",
    )

    lines.extend(
        [
            "",
            "### 完成率最低的 Agency",
            "",
            "只展示总请求数达到最小样本阈值的机构。",
            "",
        ]
    )

    lines.extend(
        _markdown_table(
            [
                "Agency",
                "请求数",
                "完成率",
                "待处理数",
                "中位时长",
            ],
            [
                [
                    row.get("agency_name", row["agency"]),
                    f"{int(row['total_requests']):,}",
                    _format_pct(row.get("completion_rate_pct")),
                    f"{int(row['pending_candidates']):,}",
                    _format_number(row.get("p50_hours")),
                ]
                for _, row in agency_by_completion.head(10).iterrows()
            ],
        )
    )

    lines.extend(
        [
            "",
            "## 5. 任务四：尚未关闭请求的积压",
            "",
        ]
    )

    backlog_rows = [
        ["请求总数", f"{overall_backlog['total_requests']:,}"],
        [
            "待处理候选",
            f"{overall_backlog['pending_candidates']:,}",
        ],
        [
            "待处理比例",
            _format_pct(overall_backlog["pending_rate_pct"]),
        ],
        [
            "积压年龄中位数（小时）",
            _format_number(overall_backlog.get("pending_age_p50_hours")),
        ],
        [
            "积压年龄 P90（小时）",
            _format_number(overall_backlog.get("pending_age_p90_hours")),
        ],
        [
            "缺失最后更新时间",
            f"{overall_backlog['missing_update_date_count']:,}",
        ],
        [
            "最后更新时间早于创建时间",
            f"{overall_backlog['invalid_update_date_count']:,}",
        ],
    ]

    lines.extend(
        _markdown_table(
            ["指标", "结果"],
            backlog_rows,
        )
    )

    lines.extend(
        [
            "",
            "> 待处理候选严格按 `closed_date` 缺失定义。"
            f"本次数据中有 "
            f"{quality.get('closed_status_without_closed_date', 0):,} "
            "条记录状态为 Closed 但关闭时间缺失，"
            "因此仍被列入待处理候选；"
            f"另有 "
            f"{quality.get('non_closed_status_with_closed_date', 0):,} "
            "条记录状态不是 Closed 但存在关闭时间，"
            "按时间口径计入已完成请求。两种状态差异均列入质量检查。",
        ]
    )

    backlog_agency = results["backlog_groups"][
        BACKLOG_AGENCY_GROUP.name
    ]
    backlog_agency = backlog_agency.loc[
        backlog_agency["pending_candidates"] > 0
    ]
    backlog_agency = _top_rows(
        backlog_agency,
        "pending_candidates",
        count=10,
    )

    lines.extend(
        [
            "",
            "### 待处理数量最多的 Agency",
            "",
        ]
    )

    lines.extend(
        _markdown_table(
            [
                "Agency",
                "待处理数",
                "占该机构请求比例",
                "积压年龄中位数",
                "积压年龄 P90",
            ],
            [
                [
                    row.get("agency_name", row["agency"]),
                    f"{int(row['pending_candidates']):,}",
                    _format_pct(row.get("pending_rate_pct")),
                    _format_number(row.get("pending_age_p50_hours")),
                    _format_number(row.get("pending_age_p90_hours")),
                ]
                for _, row in backlog_agency.iterrows()
            ],
        )
    )

    lines.extend(
        [
            "",
            "### 积压年龄分布",
            "",
        ]
    )

    age_bucket_table = build_backlog_age_buckets(overall_backlog)

    lines.extend(
        _markdown_table(
            ["年龄区间", "待处理请求", "占待处理请求比例"],
            [
                [
                    row["age_bucket"],
                    f"{int(row['pending_candidates']):,}",
                    _format_pct(row["share_of_pending_pct"]),
                ]
                for _, row in age_bucket_table.iterrows()
            ],
        )
    )

    backlog_complaint = results["backlog_groups"][
        BACKLOG_COMPLAINT_GROUP.name
    ]
    backlog_complaint = _top_rows(
        backlog_complaint,
        "pending_candidates",
        count=10,
    )

    lines.extend(
        [
            "",
            "### 待处理数量最多的投诉类型",
            "",
        ]
    )

    lines.extend(
        _markdown_table(
            [
                "投诉类型",
                "待处理数",
                "占该类型请求比例",
                "积压年龄中位数",
                "积压年龄 P90",
            ],
            [
                [
                    row["complaint_type"],
                    f"{int(row['pending_candidates']):,}",
                    _format_pct(row.get("pending_rate_pct")),
                    _format_number(row.get("pending_age_p50_hours")),
                    _format_number(row.get("pending_age_p90_hours")),
                ]
                for _, row in backlog_complaint.iterrows()
            ],
        )
    )

    lines.extend(
        [
            "",
            "## 6. 数据质量与统计限制",
            "",
        ]
    )

    quality_rows = [
        [
            "status=Closed 但无 closed_date",
            f"{quality.get('closed_status_without_closed_date', 0):,}",
        ],
        [
            "status 非 Closed 但有 closed_date",
            f"{quality.get('non_closed_status_with_closed_date', 0):,}",
        ],
        [
            "status 缺失但有 closed_date",
            f"{quality.get('missing_status_with_closed_date', 0):,}",
        ],
        [
            "closed_date 早于 created_date",
            f"{quality.get('closed_before_created', 0):,}",
        ],
        [
            "负处理时长",
            f"{quality.get('negative_duration', 0):,}",
        ],
        [
            "创建时间晚于分析截止时间",
            f"{quality.get('created_after_snapshot_cutoff', 0):,}",
        ],
        [
            "单批次内重复 unique_key",
            f"{quality.get('duplicate_unique_key_within_batch', 0):,}",
        ],
    ]

    lines.extend(
        _markdown_table(
            ["检查项", "记录数"],
            quality_rows,
        )
    )

    lines.extend(
        [
            "",
            "- `is_resolution_valid` 不能单独代表请求已完成；"
            "本分析使用 `resolution_hours` 和关闭时间判断。",
            "- 全局 `unique_key` 去重由上游预处理完成；"
            "本分析只额外检查单批次内重复。",
            "- 小样本分组不会从 CSV 中删除，"
            "但通过 `sample_sufficient` 标记，并在报告排名中排除。",
            "- 本报告没有把 `due_date` 用作主 SLA 指标，"
            "因为数据画像显示其覆盖率很低。",
            "- 如果输入只包含部分月份，所有结果都只代表这些月份，"
            "不能解释为完整年度结论。",
            "",
        ]
    )

    return "\n".join(lines)


def render_markdown_report_en(
    results: dict[str, Any],
    config: EfficiencyConfig,
    input_rows: int,
    elapsed_seconds: float,
) -> str:
    """Render the same efficiency results in English."""

    overall = results["overall"]
    overall_backlog = results["overall_backlog"]
    quality = results["data_quality"]
    efficiency_groups = results["efficiency_groups"]

    lines = [
        "# NYC 311 Government Processing Efficiency Analysis",
        "",
        "> This report analyzes Direction 4 Resolution Analysis data only.",
        "> Completion is determined by valid closure timestamps, "
        "not by the raw `status` label.",
        "",
        "## 1. Data and Definitions",
        "",
        f"- Input directory: `{config.input_dir.resolve()}`",
        f"- Output directory: `{config.output_dir.resolve()}`",
        f"- Snapshot date: `{config.snapshot_date.isoformat()}`",
        (
            "- Snapshot cutoff (exclusive): "
            f"`{quality['snapshot_cutoff_exclusive']}`"
        ),
        f"- Direction 4 records: {input_rows:,}",
        f"- Scanner batches: {quality.get('batch_count', 0):,}",
        f"- Analysis runtime: {elapsed_seconds:.2f} seconds",
        "",
        "Definitions:",
        "",
        "- A completed request has a valid `created_date`, a present "
        "`closed_date` that is not earlier than creation, and a non-negative "
        "`resolution_hours` value.",
        "- A pending candidate has a valid `created_date` and no "
        "`closed_date`.",
        "- Completion rate is completed requests divided by all Direction 4 "
        "requests.",
        "- For a 1-, 7-, or 30-day closure rate, the denominator includes "
        "only requests old enough to have the full observation window. "
        "The numerator also requires closure within that window.",
        "",
        "## 2. Task 1: Completed-Request Resolution Time",
        "",
    ]

    task_one_rows = [
        ["Completed requests", f"{overall['completed_requests']:,}"],
        ["Pending candidates", f"{overall['pending_candidates']:,}"],
        ["Completion rate", _format_pct(overall["completion_rate_pct"])],
        [
            "Mean duration (hours)",
            _format_number(overall["duration_mean_hours"]),
        ],
        [
            "Standard deviation (hours)",
            _format_number(overall["duration_std_hours"]),
        ],
        [
            "Minimum duration (hours)",
            _format_number(overall["duration_min_hours"]),
        ],
        [
            "Maximum duration (hours)",
            _format_number(overall["duration_max_hours"]),
        ],
        [
            "Median p50 (hours)",
            _format_number(overall.get("p50_hours")),
        ],
        ["p75 (hours)", _format_number(overall.get("p75_hours"))],
        ["p90 (hours)", _format_number(overall.get("p90_hours"))],
        ["p95 (hours)", _format_number(overall.get("p95_hours"))],
    ]

    for days in config.close_windows_days:
        task_one_rows.append(
            [
                f"Closed within {days} days",
                (
                    f"{int(overall[f'closed_within_{days}d_requests']):,}"
                    " / "
                    f"{int(overall[f'eligible_{days}d_requests']):,}"
                    " = "
                    f"{_format_pct(overall[f'closed_within_{days}d_rate_pct'])}"
                ),
            ]
        )

    lines.extend(
        _markdown_table(
            ["Metric", "Result"],
            task_one_rows,
        )
    )

    lines.extend(
        [
            "",
            "### Resolution-time distribution",
            "",
        ]
    )

    lines.extend(
        _markdown_table(
            ["Duration bin", "Completed requests", "Share of completed"],
            [
                [
                    row["duration_bin"],
                    f"{int(row['completed_requests']):,}",
                    _format_pct(row["share_of_completed_pct"]),
                ]
                for _, row in results["duration_bins"].iterrows()
            ],
        )
    )

    complaint = _sort_group_table(
        efficiency_groups[COMPLAINT_GROUP.name]
    )
    complaint_sufficient = complaint.loc[
        complaint.get(
            "sample_sufficient",
            pd.Series(False, index=complaint.index),
        )
    ]

    lines.extend(
        [
            "",
            "## 3. Task 2: Efficiency by Complaint Type",
            "",
            "Full results are available in "
            "`efficiency_by_complaint_type.csv` and "
            "`efficiency_by_descriptor.csv`.",
            "",
            "### Highest-volume complaint types",
            "",
        ]
    )

    lines.extend(
        _markdown_table(
            [
                "Complaint type",
                "Requests",
                "Completion rate",
                "Median hours",
                "P90 hours",
            ],
            [
                [
                    row["complaint_type"],
                    f"{int(row['total_requests']):,}",
                    _format_pct(row.get("completion_rate_pct")),
                    _format_number(row.get("p50_hours")),
                    _format_number(row.get("p90_hours")),
                ]
                for _, row in _top_rows(
                    complaint,
                    "total_requests",
                    count=10,
                ).iterrows()
            ],
        )
    )

    lines.extend(
        [
            "",
            "### Longest P90 resolution time by complaint type",
            "",
            "Only groups meeting the completed-sample threshold are ranked.",
            "",
        ]
    )

    lines.extend(
        _markdown_table(
            [
                "Complaint type",
                "Completed sample",
                "Median hours",
                "P90 hours",
                "30-day closure rate",
            ],
            [
                [
                    row["complaint_type"],
                    f"{int(row['completed_requests']):,}",
                    _format_number(row.get("p50_hours")),
                    _format_number(row.get("p90_hours")),
                    _format_pct(
                        row.get("closed_within_30d_rate_pct")
                    ),
                ]
                for _, row in _top_rows(
                    complaint_sufficient,
                    "p90_hours",
                    count=10,
                    ascending=False,
                ).iterrows()
            ],
        )
    )

    complaint_by_completion = complaint.loc[
        complaint["total_requests"] >= config.min_group_size
    ].sort_values(
        "completion_rate_pct",
        ascending=True,
        na_position="last",
    )

    lines.extend(
        [
            "",
            "### Lowest completion rates by complaint type",
            "",
            "Only groups meeting the total-request sample threshold are ranked.",
            "",
        ]
    )

    lines.extend(
        _markdown_table(
            [
                "Complaint type",
                "Requests",
                "Completion rate",
                "Pending",
                "Median hours",
            ],
            [
                [
                    row["complaint_type"],
                    f"{int(row['total_requests']):,}",
                    _format_pct(row.get("completion_rate_pct")),
                    f"{int(row['pending_candidates']):,}",
                    _format_number(row.get("p50_hours")),
                ]
                for _, row in complaint_by_completion.head(10).iterrows()
            ],
        )
    )

    borough = _sort_group_table(
        efficiency_groups[BOROUGH_GROUP.name]
    )
    agency = _sort_group_table(
        efficiency_groups[AGENCY_GROUP.name]
    )

    lines.extend(
        [
            "",
            "## 4. Task 3: Efficiency by Borough and Agency",
            "",
            "### Borough",
            "",
        ]
    )

    lines.extend(
        _markdown_table(
            [
                "Borough",
                "Requests",
                "Completion rate",
                "Median hours",
                "P90 hours",
                "Pending",
            ],
            [
                [
                    row["borough_clean"],
                    f"{int(row['total_requests']):,}",
                    _format_pct(row.get("completion_rate_pct")),
                    _format_number(row.get("p50_hours")),
                    _format_number(row.get("p90_hours")),
                    f"{int(row['pending_candidates']):,}",
                ]
                for _, row in borough.head(10).iterrows()
            ],
        )
    )

    lines.extend(
        [
            "",
            "### Agencies with the largest workload",
            "",
        ]
    )

    lines.extend(
        _markdown_table(
            [
                "Agency",
                "Requests",
                "Completion rate",
                "Median hours",
                "P90 hours",
                "Pending",
            ],
            [
                [
                    row.get("agency_name", row["agency"]),
                    f"{int(row['total_requests']):,}",
                    _format_pct(row.get("completion_rate_pct")),
                    _format_number(row.get("p50_hours")),
                    _format_number(row.get("p90_hours")),
                    f"{int(row['pending_candidates']):,}",
                ]
                for _, row in _top_rows(
                    agency,
                    "total_requests",
                    count=10,
                ).iterrows()
            ],
        )
    )

    agency_sufficient = agency.loc[
        agency.get(
            "sample_sufficient",
            pd.Series(False, index=agency.index),
        )
    ]

    lines.extend(
        [
            "",
            "### Longest P90 resolution time by agency",
            "",
            "Only agencies meeting the completed-sample threshold are ranked.",
            "",
        ]
    )

    lines.extend(
        _markdown_table(
            [
                "Agency",
                "Completed sample",
                "Median hours",
                "P90 hours",
                "30-day closure rate",
            ],
            [
                [
                    row.get("agency_name", row["agency"]),
                    f"{int(row['completed_requests']):,}",
                    _format_number(row.get("p50_hours")),
                    _format_number(row.get("p90_hours")),
                    _format_pct(
                        row.get("closed_within_30d_rate_pct")
                    ),
                ]
                for _, row in _top_rows(
                    agency_sufficient,
                    "p90_hours",
                    count=10,
                    ascending=False,
                ).iterrows()
            ],
        )
    )

    agency_by_completion = agency.loc[
        agency["total_requests"] >= config.min_group_size
    ].sort_values(
        "completion_rate_pct",
        ascending=True,
        na_position="last",
    )

    lines.extend(
        [
            "",
            "### Lowest completion rates by agency",
            "",
            "Only agencies meeting the total-request sample threshold are ranked.",
            "",
        ]
    )

    lines.extend(
        _markdown_table(
            [
                "Agency",
                "Requests",
                "Completion rate",
                "Pending",
                "Median hours",
            ],
            [
                [
                    row.get("agency_name", row["agency"]),
                    f"{int(row['total_requests']):,}",
                    _format_pct(row.get("completion_rate_pct")),
                    f"{int(row['pending_candidates']):,}",
                    _format_number(row.get("p50_hours")),
                ]
                for _, row in agency_by_completion.head(10).iterrows()
            ],
        )
    )

    lines.extend(
        [
            "",
            "## 5. Task 4: Pending-Request Backlog",
            "",
        ]
    )

    lines.extend(
        _markdown_table(
            ["Metric", "Result"],
            [
                ["Total requests", f"{overall_backlog['total_requests']:,}"],
                [
                    "Pending candidates",
                    f"{overall_backlog['pending_candidates']:,}",
                ],
                [
                    "Pending rate",
                    _format_pct(overall_backlog["pending_rate_pct"]),
                ],
                [
                    "Median backlog age (hours)",
                    _format_number(
                        overall_backlog.get("pending_age_p50_hours")
                    ),
                ],
                [
                    "P90 backlog age (hours)",
                    _format_number(
                        overall_backlog.get("pending_age_p90_hours")
                    ),
                ],
                [
                    "Missing last-update timestamps",
                    f"{overall_backlog['missing_update_date_count']:,}",
                ],
                [
                    "Last update earlier than creation",
                    f"{overall_backlog['invalid_update_date_count']:,}",
                ],
            ],
        )
    )

    lines.extend(
        [
            "",
            "> Pending status is defined strictly by a missing `closed_date`.",
            f" This dataset contains "
            f"{quality.get('closed_status_without_closed_date', 0):,} "
            "records with status Closed but no closure timestamp; they remain "
            "pending candidates under the date-based definition. It also "
            f"contains "
            f"{quality.get('non_closed_status_with_closed_date', 0):,} "
            "records with a non-Closed status and a closure timestamp; they "
            "are treated as completed under the date-based definition. "
            "Both inconsistencies are reported in the quality section.",
        ]
    )

    backlog_agency = results["backlog_groups"][
        BACKLOG_AGENCY_GROUP.name
    ]
    backlog_agency = backlog_agency.loc[
        backlog_agency["pending_candidates"] > 0
    ]
    backlog_agency = _top_rows(
        backlog_agency,
        "pending_candidates",
        count=10,
    )

    lines.extend(
        [
            "",
            "### Agencies with the largest pending backlogs",
            "",
        ]
    )

    lines.extend(
        _markdown_table(
            [
                "Agency",
                "Pending",
                "Pending share",
                "Median age",
                "P90 age",
            ],
            [
                [
                    row.get("agency_name", row["agency"]),
                    f"{int(row['pending_candidates']):,}",
                    _format_pct(row.get("pending_rate_pct")),
                    _format_number(row.get("pending_age_p50_hours")),
                    _format_number(row.get("pending_age_p90_hours")),
                ]
                for _, row in backlog_agency.iterrows()
            ],
        )
    )

    lines.extend(
        [
            "",
            "### Backlog-age distribution",
            "",
        ]
    )

    age_bucket_table = build_backlog_age_buckets(overall_backlog)

    lines.extend(
        _markdown_table(
            ["Age bucket", "Pending requests", "Share of pending"],
            [
                [
                    row["age_bucket"],
                    f"{int(row['pending_candidates']):,}",
                    _format_pct(row["share_of_pending_pct"]),
                ]
                for _, row in age_bucket_table.iterrows()
            ],
        )
    )

    backlog_complaint = results["backlog_groups"][
        BACKLOG_COMPLAINT_GROUP.name
    ]
    backlog_complaint = _top_rows(
        backlog_complaint,
        "pending_candidates",
        count=10,
    )

    lines.extend(
        [
            "",
            "### Complaint types with the largest pending backlogs",
            "",
        ]
    )

    lines.extend(
        _markdown_table(
            [
                "Complaint type",
                "Pending",
                "Pending share",
                "Median age",
                "P90 age",
            ],
            [
                [
                    row["complaint_type"],
                    f"{int(row['pending_candidates']):,}",
                    _format_pct(row.get("pending_rate_pct")),
                    _format_number(row.get("pending_age_p50_hours")),
                    _format_number(row.get("pending_age_p90_hours")),
                ]
                for _, row in backlog_complaint.iterrows()
            ],
        )
    )

    lines.extend(
        [
            "",
            "## 6. Data Quality and Statistical Limitations",
            "",
        ]
    )

    lines.extend(
        _markdown_table(
            ["Check", "Records"],
            [
                [
                    "status Closed but closed_date missing",
                    f"{quality.get('closed_status_without_closed_date', 0):,}",
                ],
                [
                    "status not Closed but closed_date present",
                    f"{quality.get('non_closed_status_with_closed_date', 0):,}",
                ],
                [
                    "status missing but closed_date present",
                    f"{quality.get('missing_status_with_closed_date', 0):,}",
                ],
                [
                    "closed_date earlier than created_date",
                    f"{quality.get('closed_before_created', 0):,}",
                ],
                [
                    "Negative resolution duration",
                    f"{quality.get('negative_duration', 0):,}",
                ],
                [
                    "created_date after the analysis cutoff",
                    f"{quality.get('created_after_snapshot_cutoff', 0):,}",
                ],
                [
                    "Duplicate unique_key within a batch",
                    f"{quality.get('duplicate_unique_key_within_batch', 0):,}",
                ],
            ],
        )
    )

    lines.extend(
        [
            "",
            "- `is_resolution_valid` alone is not a completed-request flag. "
            "This analysis uses closure timestamps and `resolution_hours`.",
            "- Global `unique_key` deduplication is performed upstream. "
            "This analysis only checks duplicates within each scanner batch.",
            "- Small groups remain in the CSV outputs but are flagged by "
            "`sample_sufficient` and excluded from report rankings.",
            "- `due_date` is not used as a primary SLA metric because the "
            "data profile shows very low coverage.",
            "- If the input contains only a subset of months, all results "
            "represent that subset and should not be generalized to the "
            "complete study period.",
            "",
        ]
    )

    return "\n".join(lines)


def write_analysis_outputs(
    results: dict[str, Any],
    config: EfficiencyConfig,
    input_rows: int,
    elapsed_seconds: float,
) -> dict[str, Any]:
    """Write all task tables, quality data, manifest, and Markdown report."""

    output_dir = config.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)

    overall = results["overall"]
    overall_backlog = results["overall_backlog"]
    quality = results["data_quality"]
    efficiency_groups = results["efficiency_groups"]
    backlog_groups = results["backlog_groups"]

    quality_payload = {
        **quality,
        "input_row_count": input_rows,
        "processed_row_count": quality.get(
            "rows_processed",
            0,
        ),
        "completion_definition": (
            "created_date valid AND closed_date present AND "
            "resolution_hours not null AND resolution_hours >= 0"
        ),
        "pending_definition": (
            "created_date valid AND closed_date missing"
        ),
        "snapshot_rule": (
            "snapshot_cutoff_exclusive = snapshot_date + 1 day; "
            "ages use the end of the explicit snapshot date"
        ),
        "close_window_rule": (
            "For a window D, denominator includes requests created at "
            "least D days before the cutoff; numerator also requires "
            "the request to close within D days."
        ),
        "quantile_method": (
            "Empirical quantiles from all completed durations retained "
            "in memory by grouping level; duration samples are stored "
            "as float32 to reduce peak memory."
        ),
        "reconciliation_passed": True,
    }

    _write_json_atomic(
        output_dir / "data_quality_summary.json",
        quality_payload,
    )

    _write_dataframe_atomic(
        output_dir / "completed_duration_summary.csv",
        pd.DataFrame([overall]),
    )

    _write_dataframe_atomic(
        output_dir / "completed_duration_bins.csv",
        results["duration_bins"],
    )

    for spec in EFFICIENCY_GROUPS:
        dataframe = _sort_group_table(
            efficiency_groups[spec.name]
        )
        _write_dataframe_atomic(
            output_dir / spec.output_filename,
            dataframe,
        )

    _write_dataframe_atomic(
        output_dir / "backlog_summary.csv",
        pd.DataFrame([overall_backlog]),
    )

    _write_dataframe_atomic(
        output_dir / "backlog_age_buckets.csv",
        build_backlog_age_buckets(overall_backlog),
    )

    for spec in BACKLOG_GROUPS:
        dataframe = _sort_group_table(
            backlog_groups[spec.name]
        )
        _write_dataframe_atomic(
            output_dir / spec.output_filename,
            dataframe,
        )

    _write_dataframe_atomic(
        output_dir / "status_consistency_summary.csv",
        build_status_consistency_table(quality),
    )

    report_text_zh = render_markdown_report(
        results=results,
        config=config,
        input_rows=input_rows,
        elapsed_seconds=elapsed_seconds,
    )

    report_text_en = render_markdown_report_en(
        results=results,
        config=config,
        input_rows=input_rows,
        elapsed_seconds=elapsed_seconds,
    )

    report_path_zh = output_dir / "analysis_report.md"
    report_path_en = output_dir / "analysis_report_en.md"

    _write_text_atomic(report_path_zh, report_text_zh)
    _write_text_atomic(report_path_en, report_text_en)

    manifest = {
        "analysis": "NYC 311 government processing efficiency",
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(
            timespec="seconds"
        ),
        "input_dir": str(config.input_dir.resolve()),
        "output_dir": str(output_dir.resolve()),
        "snapshot_date": config.snapshot_date.isoformat(),
        "batch_size": config.batch_size,
        "min_group_size": config.min_group_size,
        "close_windows_days": list(config.close_windows_days),
        "quantiles": list(config.quantiles),
        "input_row_count": input_rows,
        "processed_row_count": quality.get("rows_processed", 0),
        "reconciliation_passed": True,
        "output_files": list(RESULT_FILE_NAMES),
    }

    _write_json_atomic(
        output_dir / "analysis_manifest.json",
        manifest,
    )

    return {
        "report_path": report_path_zh,
        "report_path_en": report_path_en,
        "quality_path": output_dir / "data_quality_summary.json",
        "manifest_path": output_dir / "analysis_manifest.json",
    }
