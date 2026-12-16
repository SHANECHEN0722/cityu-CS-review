"""Write NYC 311 temporal tables, JSON metadata, and bilingual reports."""

from __future__ import annotations

import json
import numbers
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from temporal_config import OUTPUT_FILES, TemporalConfig


TABLE_OUTPUTS = {
    "temporal_monthly_coverage.csv": "monthly_coverage",
    "temporal_yearly_counts.csv": "yearly_counts",
    "temporal_daily_trend.csv": "daily_trend",
    "temporal_monthly_trend.csv": "monthly_trend",
    "temporal_yoy_same_period.csv": "yoy_same_period",
    "temporal_month_of_year_profile.csv": "month_of_year_profile",
    "temporal_year_month_heatmap.csv": "year_month_heatmap",
    "temporal_weekday_profile.csv": "weekday_profile",
    "temporal_workday_weekend_comparison.csv": "workday_weekend",
    "temporal_hour_profile.csv": "hour_profile",
    "temporal_weekday_hour_heatmap.csv": "weekday_hour_heatmap",
    "temporal_peak_hours.csv": "peak_hours",
    "temporal_top_complaint_monthly.csv": "top_complaint_monthly",
    "temporal_top_complaint_seasonal_profile.csv": (
        "top_complaint_seasonal"
    ),
    "temporal_complaint_month_heatmap.csv": "complaint_month_heatmap",
    "temporal_high_demand_days.csv": "high_demand_days",
}


def _jsonable(value: Any) -> Any:

    if isinstance(value, dict):
        return {
            str(key): _jsonable(item)
            for key, item in value.items()
        }

    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]

    if hasattr(value, "item"):
        try:
            return value.item()
        except (ValueError, AttributeError):
            pass

    return value


def write_json_atomic(path: Path, data: dict[str, Any]) -> None:

    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(path.name + ".tmp")
    temp_path.write_text(
        json.dumps(
            _jsonable(data),
            ensure_ascii=False,
            indent=2,
            allow_nan=False,
        ),
        encoding="utf-8",
    )
    temp_path.replace(path)


def write_csv_atomic(path: Path, dataframe: pd.DataFrame) -> None:

    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(path.name + ".tmp")
    dataframe.to_csv(
        temp_path,
        index=False,
        encoding="utf-8-sig",
    )
    temp_path.replace(path)


def write_text_atomic(path: Path, text: str) -> None:

    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(path.name + ".tmp")
    temp_path.write_text(text, encoding="utf-8")
    temp_path.replace(path)


def format_number(value: Any, digits: int = 2) -> str:

    if value is None or pd.isna(value):
        return "-"

    if isinstance(value, numbers.Real) and not isinstance(value, bool):
        return f"{value:,.{digits}f}"

    return str(value)


def format_percent(value: Any) -> str:

    if value is None or pd.isna(value):
        return "-"

    return f"{float(value):.2f}%"


def markdown_table(headers, rows) -> list[str]:

    lines = [
        "| " + " | ".join(headers) + " |",
        "|" + "|".join(["---"] * len(headers)) + "|",
    ]

    for row in rows:
        lines.append(
            "| "
            + " | ".join(
                str(value).replace("|", "\\|").replace("\n", " ")
                for value in row
            )
            + " |"
        )

    return lines


def _summary_values(results: dict[str, Any]) -> dict[str, Any]:

    coverage = results["coverage"]
    daily = results["daily_trend"]
    yearly = results["yearly_counts"]
    seasonal = results["month_of_year_profile"].dropna(
        subset=["seasonal_index"]
    )
    weekday = results["weekday_profile"].dropna(
        subset=["daily_average_requests"]
    )
    peak_hours = results["peak_hours"]
    complaint_monthly = results["top_complaint_monthly"]
    anomalies = results["high_demand_days"]

    peak_day = daily.loc[daily["request_count"].idxmax()]
    peak_month = results["monthly_trend"].loc[
        results["monthly_trend"]["request_count"].idxmax()
    ]
    peak_year = yearly.loc[yearly["request_count"].idxmax()]

    seasonal_high = (
        seasonal.loc[seasonal["seasonal_index"].idxmax()]
        if not seasonal.empty
        else None
    )
    seasonal_low = (
        seasonal.loc[seasonal["seasonal_index"].idxmin()]
        if not seasonal.empty
        else None
    )
    weekday_high = (
        weekday.loc[weekday["daily_average_requests"].idxmax()]
        if not weekday.empty
        else None
    )

    complaint_totals = (
        complaint_monthly.loc[
            complaint_monthly["complaint_type"] != "Other"
        ]
        .groupby("complaint_type", as_index=False)["request_count"]
        .sum()
        .sort_values("request_count", ascending=False)
    )

    return {
        "coverage": coverage,
        "peak_day": peak_day,
        "peak_month": peak_month,
        "peak_year": peak_year,
        "seasonal_high": seasonal_high,
        "seasonal_low": seasonal_low,
        "weekday_high": weekday_high,
        "peak_hours": peak_hours,
        "complaint_totals": complaint_totals,
        "anomalies": anomalies,
    }


def render_report_zh(
    results: dict[str, Any],
    config: TemporalConfig,
    input_rows: int,
    elapsed_seconds: float,
) -> str:

    summary = _summary_values(results)
    coverage = summary["coverage"]
    quality = results["quality"]

    lines = [
        "# NYC 311 时序特征分析",
        "",
        "> 本报告只描述时间模式，不进行预测或因果推断。",
        "",
        "## 1. 数据范围与口径",
        "",
        f"- 输入目录：`{config.input_dir.resolve()}`",
        f"- 数据快照日期：`{config.snapshot_date.isoformat()}`",
        f"- 数据开始日期：`{coverage['data_start_date']}`",
        f"- 数据结束日期：`{coverage['data_end_date']}`",
        f"- 有效观察天数：{coverage['observed_days']:,}",
        f"- 完整月份：{coverage['complete_months']}",
        f"- 部分月份：{coverage['partial_months']}",
        f"- 有效请求总数：{coverage['total_requests']:,}",
        f"- Direction 2 原始记录数：{input_rows:,}",
        f"- 分析耗时：{elapsed_seconds:.2f} 秒",
        "",
        "时间使用 NYC 本地墙上时间。部分月份不进入月度季节性平均值。",
        "",
        "## 2. 长期趋势",
        "",
    ]

    lines.extend(
        markdown_table(
            ["指标", "结果"],
            [
                [
                    "单日请求量最高日期",
                    (
                        f"{pd.Timestamp(summary['peak_day']['date']).date()}"
                        f"（{int(summary['peak_day']['request_count']):,}）"
                    ),
                ],
                [
                    "单月请求量最高月份",
                    (
                        f"{summary['peak_month']['year_month']}"
                        f"（{int(summary['peak_month']['request_count']):,}）"
                    ),
                ],
                [
                    "请求量最高年份",
                    (
                        f"{int(summary['peak_year']['year'])}"
                        f"（{int(summary['peak_year']['request_count']):,}）"
                    ),
                ],
            ],
        )
    )

    yoy = results["yoy_same_period"].iloc[0]

    lines.extend(
        [
            "",
            "最新年份与上一年度同期比较：",
            "",
        ]
    )
    lines.extend(
        markdown_table(
            ["最新年份", "上一年", "截止日期", "最新计数", "上一年计数", "变化"],
            [
                [
                    int(yoy["latest_year"]),
                    int(yoy["previous_year"]),
                    yoy["cutoff_month_day"],
                    format_number(yoy["latest_year_requests"], 0),
                    format_number(yoy["previous_year_requests"], 0),
                    format_percent(yoy["change_pct"]),
                ]
            ],
        )
    )

    lines.extend(
        [
            "",
            "## 3. 月度季节性",
            "",
        ]
    )

    if summary["seasonal_high"] is not None:
        high = summary["seasonal_high"]
        low = summary["seasonal_low"]
        lines.extend(
            markdown_table(
                ["指标", "月份", "日均请求量", "季节性指数"],
                [
                    [
                        "最高月份",
                        int(high["month_of_year"]),
                        format_number(high["daily_average_requests"]),
                        format_number(high["seasonal_index"], 3),
                    ],
                    [
                        "最低月份",
                        int(low["month_of_year"]),
                        format_number(low["daily_average_requests"]),
                        format_number(low["seasonal_index"], 3),
                    ],
                ],
            )
        )
    else:
        lines.append("当前没有足够的完整月份计算月度季节性。")

    lines.extend(
        [
            "",
            "## 4. 星期与小时周期",
            "",
        ]
    )

    weekday_high = summary["weekday_high"]
    weekend = results["workday_weekend"].iloc[0]

    lines.extend(
        markdown_table(
            ["指标", "结果"],
            [
                [
                    "日均请求量最高星期",
                    (
                        f"{weekday_high['day_of_week']}"
                        f"（{format_number(weekday_high['daily_average_requests'])}）"
                        if weekday_high is not None
                        else "-"
                    ),
                ],
                [
                    "周末/工作日日均比例",
                    format_number(
                        weekend["weekend_to_workday_ratio"],
                        3,
                    ),
                ],
            ],
        )
    )

    lines.extend(
        [
            "",
            "请求量最高的三个小时：",
            "",
        ]
    )
    lines.extend(
        markdown_table(
            ["排名", "小时", "请求数", "占比"],
            [
                [
                    int(row["rank"]),
                    f"{int(row['hour']):02d}:00",
                    f"{int(row['request_count']):,}",
                    format_percent(row["share_of_total_requests_pct"]),
                ]
                for _, row in summary["peak_hours"].iterrows()
            ],
        )
    )
    top_hour_share = (
        summary["peak_hours"]["top_3_hour_share_pct"].iloc[0]
        if not summary["peak_hours"].empty
        else None
    )
    lines.append(
        f"\n前三个高峰小时合计占比："
        f"{format_percent(top_hour_share)}。"
    )

    lines.extend(
        [
            "",
            "## 5. 主要投诉类型",
            "",
        ]
    )
    lines.extend(
        markdown_table(
            ["投诉类型", "请求数"],
            [
                [
                    row["complaint_type"],
                    f"{int(row['request_count']):,}",
                ]
                for _, row in summary["complaint_totals"].head(10).iterrows()
            ],
        )
    )

    lines.extend(
        [
            "",
            "投诉类型 × 月份数据见 "
            "`temporal_top_complaint_seasonal_profile.csv`。",
            "",
            "## 6. 明显高需求日期",
            "",
            (
                f"共识别 {len(summary['anomalies']):,} 个高需求日期。"
            ),
            "",
        ]
    )

    if summary["anomalies"].empty:
        lines.append("当前数据没有达到默认高需求阈值。")
    else:
        lines.extend(
            markdown_table(
                [
                    "日期",
                    "请求数",
                    "最近基线中位数",
                    "稳健 Z",
                    "主要投诉类型",
                ],
                [
                    [
                        row["date"],
                        f"{int(row['request_count']):,}",
                        format_number(row["rolling_median_30d"]),
                        format_number(row["robust_z_score"], 2),
                        row["dominant_complaint_type"],
                    ]
                    for _, row in summary["anomalies"].head(20).iterrows()
                ],
            )
        )

    lines.extend(
        [
            "",
            "## 7. 数据质量",
            "",
        ]
    )
    lines.extend(
        markdown_table(
            ["检查项", "数量"],
            [
                [
                    "created_date 无效或缺失",
                    f"{quality.get('invalid_or_missing_created_date', 0):,}",
                ],
                [
                    "created_date 晚于快照日期",
                    f"{quality.get('created_after_snapshot_date', 0):,}",
                ],
                [
                    "单批次内重复 unique_key",
                    f"{quality.get('duplicate_unique_key_within_batch', 0):,}",
                ],
                [
                    "缺失 complaint_type",
                    f"{quality.get('missing_complaint_type', 0):,}",
                ],
            ],
        )
    )

    lines.extend(
        [
            "",
            "- 全局 `unique_key` 去重由第 3 步预处理完成。",
            "- 请求数表示 Service Request 数量，不等同于独立市民人数。",
            "- 高需求日期使用前 30 天中位数和 MAD，不包含当天。",
            "- 部分月份不参与月度季节性平均。",
            "",
        ]
    )

    return "\n".join(lines)


def render_report_en(
    results: dict[str, Any],
    config: TemporalConfig,
    input_rows: int,
    elapsed_seconds: float,
) -> str:

    summary = _summary_values(results)
    coverage = summary["coverage"]
    quality = results["quality"]

    lines = [
        "# NYC 311 Temporal Pattern Analysis",
        "",
        "> This report describes temporal patterns only. "
        "It does not provide forecasting or causal inference.",
        "",
        "## 1. Data Range and Definitions",
        "",
        f"- Input directory: `{config.input_dir.resolve()}`",
        f"- Snapshot date: `{config.snapshot_date.isoformat()}`",
        f"- Data start: `{coverage['data_start_date']}`",
        f"- Data end: `{coverage['data_end_date']}`",
        f"- Observed days: {coverage['observed_days']:,}",
        f"- Complete months: {coverage['complete_months']}",
        f"- Partial months: {coverage['partial_months']}",
        f"- Valid requests: {coverage['total_requests']:,}",
        f"- Direction 2 input rows: {input_rows:,}",
        f"- Analysis runtime: {elapsed_seconds:.2f} seconds",
        "",
        "Timestamps use NYC local wall-clock time. "
        "Partial months are excluded from monthly seasonal averages.",
        "",
        "## 2. Long-Term Trend",
        "",
    ]

    lines.extend(
        markdown_table(
            ["Metric", "Result"],
            [
                [
                    "Highest daily request count",
                    (
                        f"{pd.Timestamp(summary['peak_day']['date']).date()} "
                        f"({int(summary['peak_day']['request_count']):,})"
                    ),
                ],
                [
                    "Highest monthly request count",
                    (
                        f"{summary['peak_month']['year_month']} "
                        f"({int(summary['peak_month']['request_count']):,})"
                    ),
                ],
                [
                    "Highest annual request count",
                    (
                        f"{int(summary['peak_year']['year'])} "
                        f"({int(summary['peak_year']['request_count']):,})"
                    ),
                ],
            ],
        )
    )

    yoy = results["yoy_same_period"].iloc[0]
    lines.extend(
        [
            "",
            "Same-period comparison:",
            "",
        ]
    )
    lines.extend(
        markdown_table(
            ["Latest year", "Previous year", "Cutoff", "Latest", "Previous", "Change"],
            [
                [
                    int(yoy["latest_year"]),
                    int(yoy["previous_year"]),
                    yoy["cutoff_month_day"],
                    format_number(yoy["latest_year_requests"], 0),
                    format_number(yoy["previous_year_requests"], 0),
                    format_percent(yoy["change_pct"]),
                ]
            ],
        )
    )

    lines.extend(
        [
            "",
            "## 3. Monthly Seasonality",
            "",
        ]
    )

    if summary["seasonal_high"] is not None:
        high = summary["seasonal_high"]
        low = summary["seasonal_low"]
        lines.extend(
            markdown_table(
                ["Metric", "Month", "Average daily requests", "Seasonal index"],
                [
                    [
                        "Highest month",
                        int(high["month_of_year"]),
                        format_number(high["daily_average_requests"]),
                        format_number(high["seasonal_index"], 3),
                    ],
                    [
                        "Lowest month",
                        int(low["month_of_year"]),
                        format_number(low["daily_average_requests"]),
                        format_number(low["seasonal_index"], 3),
                    ],
                ],
            )
        )
    else:
        lines.append("Not enough complete months for seasonal averages.")

    lines.extend(
        [
            "",
            "## 4. Weekly and Hourly Cycles",
            "",
        ]
    )

    weekday_high = summary["weekday_high"]
    weekend = results["workday_weekend"].iloc[0]
    lines.extend(
        markdown_table(
            ["Metric", "Result"],
            [
                [
                    "Weekday with highest daily average",
                    (
                        f"{weekday_high['day_of_week']} "
                        f"({format_number(weekday_high['daily_average_requests'])})"
                        if weekday_high is not None
                        else "-"
                    ),
                ],
                [
                    "Weekend/workday average ratio",
                    format_number(
                        weekend["weekend_to_workday_ratio"],
                        3,
                    ),
                ],
            ],
        )
    )

    lines.extend(
        [
            "",
            "Top three hours:",
            "",
        ]
    )
    lines.extend(
        markdown_table(
            ["Rank", "Hour", "Requests", "Share"],
            [
                [
                    int(row["rank"]),
                    f"{int(row['hour']):02d}:00",
                    f"{int(row['request_count']):,}",
                    format_percent(row["share_of_total_requests_pct"]),
                ]
                for _, row in summary["peak_hours"].iterrows()
            ],
        )
    )
    top_hour_share = (
        summary["peak_hours"]["top_3_hour_share_pct"].iloc[0]
        if not summary["peak_hours"].empty
        else None
    )
    lines.append(
        f"\nCombined share of the top three hours: "
        f"{format_percent(top_hour_share)}."
    )

    lines.extend(
        [
            "",
            "## 5. Major Complaint Types",
            "",
        ]
    )
    lines.extend(
        markdown_table(
            ["Complaint type", "Requests"],
            [
                [
                    row["complaint_type"],
                    f"{int(row['request_count']):,}",
                ]
                for _, row in summary["complaint_totals"].head(10).iterrows()
            ],
        )
    )

    lines.extend(
        [
            "",
            "## 6. High-Demand Days",
            "",
            f"Detected high-demand days: {len(summary['anomalies']):,}.",
            "",
        ]
    )

    if summary["anomalies"].empty:
        lines.append("No date met the default high-demand threshold.")
    else:
        lines.extend(
            markdown_table(
                [
                    "Date",
                    "Requests",
                    "Rolling median",
                    "Robust Z",
                    "Dominant complaint",
                ],
                [
                    [
                        row["date"],
                        f"{int(row['request_count']):,}",
                        format_number(row["rolling_median_30d"]),
                        format_number(row["robust_z_score"], 2),
                        row["dominant_complaint_type"],
                    ]
                    for _, row in summary["anomalies"].head(20).iterrows()
                ],
            )
        )

    lines.extend(
        [
            "",
            "## 7. Data Quality",
            "",
        ]
    )
    lines.extend(
        markdown_table(
            ["Check", "Records"],
            [
                [
                    "Invalid or missing created_date",
                    f"{quality.get('invalid_or_missing_created_date', 0):,}",
                ],
                [
                    "created_date after snapshot date",
                    f"{quality.get('created_after_snapshot_date', 0):,}",
                ],
                [
                    "Duplicate unique_key within a batch",
                    f"{quality.get('duplicate_unique_key_within_batch', 0):,}",
                ],
                [
                    "Missing complaint_type",
                    f"{quality.get('missing_complaint_type', 0):,}",
                ],
            ],
        )
    )
    lines.extend(
        [
            "",
            "- Global unique_key deduplication is performed upstream.",
            "- Request counts are service requests, not unique citizens.",
            "- High-demand detection uses the previous 30 days only.",
            "- Partial months are excluded from monthly seasonal averages.",
            "",
        ]
    )

    return "\n".join(lines)


def write_temporal_outputs(
    results: dict[str, Any],
    config: TemporalConfig,
    input_rows: int,
    elapsed_seconds: float,
) -> dict[str, Path]:

    output_dir = config.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)

    write_json_atomic(
        output_dir / "temporal_coverage_summary.json",
        results["coverage"],
    )
    write_json_atomic(
        output_dir / "temporal_data_quality.json",
        results["quality"],
    )

    for filename, result_key in TABLE_OUTPUTS.items():
        write_csv_atomic(
            output_dir / filename,
            results[result_key],
        )

    zh_report = render_report_zh(
        results,
        config,
        input_rows,
        elapsed_seconds,
    )
    en_report = render_report_en(
        results,
        config,
        input_rows,
        elapsed_seconds,
    )

    report_zh = output_dir / "temporal_analysis_report.md"
    report_en = output_dir / "temporal_analysis_report_en.md"

    write_text_atomic(report_zh, zh_report)
    write_text_atomic(report_en, en_report)

    manifest = {
        "analysis": "NYC 311 temporal pattern analysis",
        "input_dir": str(config.input_dir.resolve()),
        "output_dir": str(output_dir.resolve()),
        "snapshot_date": config.snapshot_date.isoformat(),
        "input_rows": input_rows,
        "valid_requests": results["coverage"]["total_requests"],
        "batch_size": config.batch_size,
        "top_n_complaints": config.top_n_complaints,
        "rolling_window_days": config.rolling_window_days,
        "minimum_baseline_days": config.minimum_baseline_days,
        "robust_z_threshold": config.robust_z_threshold,
        "high_demand_ratio": config.high_demand_ratio,
        "elapsed_seconds": elapsed_seconds,
        "generated_at": datetime.now(
            timezone.utc
        ).astimezone().isoformat(timespec="seconds"),
        "output_files": list(OUTPUT_FILES),
    }

    write_json_atomic(
        output_dir / "temporal_manifest.json",
        manifest,
    )

    return {
        "report_zh": report_zh,
        "report_en": report_en,
        "manifest": output_dir / "temporal_manifest.json",
    }
