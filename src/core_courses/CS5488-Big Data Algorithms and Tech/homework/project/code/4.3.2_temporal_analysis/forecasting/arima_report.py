"""Write SARIMA diagnostics, forecasts, JSON metadata, and bilingual reports."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from arima_config import ARIMAConfig, OUTPUT_FILES


TABLE_OUTPUTS = {
    "arima_monthly_series.csv": "monthly_coverage",
    "arima_stationarity_tests.csv": "stationarity_tests",
    "arima_acf_pacf.csv": "acf_pacf",
    "arima_model_candidates.csv": "candidates",
    "arima_backtest_metrics.csv": "backtest",
    "arima_residual_diagnostics.csv": "residual_diagnostics",
    "arima_forecast_monthly.csv": "forecast_monthly",
    "arima_forecast_annual.csv": "forecast_annual",
}


def _jsonable(value: Any) -> Any:

    if isinstance(value, dict):
        return {
            str(key): _jsonable(item)
            for key, item in value.items()
        }

    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]

    if isinstance(value, (pd.Timestamp, pd.Period)):
        return str(value)

    if isinstance(value, float) and not np.isfinite(value):
        return None

    if isinstance(value, (np.integer, np.floating, np.bool_)):
        return _jsonable(value.item())

    return value


def write_json_atomic(path: Path, data: Any) -> None:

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


def write_csv_atomic(
    path: Path,
    dataframe: pd.DataFrame,
    columns: list[str] | None = None,
) -> None:

    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(path.name + ".tmp")
    dataframe.to_csv(
        temp_path,
        index=False,
        encoding="utf-8-sig",
        columns=columns,
    )
    temp_path.replace(path)


def write_text_atomic(path: Path, content: str) -> None:

    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(path.name + ".tmp")
    temp_path.write_text(content, encoding="utf-8")
    temp_path.replace(path)


def format_number(value: Any, digits: int = 2) -> str:

    if value is None or pd.isna(value):
        return "-"

    if isinstance(value, (int, float, np.number)) and not isinstance(
        value,
        (bool, np.bool_),
    ):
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


def _forecast_columns(config: ARIMAConfig) -> list[str]:

    columns = [
        "month",
        "forecast_daily_average_requests",
        "days_in_month",
        "forecast_requests",
    ]

    for level in config.forecast_confidence_levels:
        label = int(round(level * 100))
        columns.extend(
            [
                f"lower_{label}_daily_average",
                f"upper_{label}_daily_average",
                f"lower_{label}_requests",
                f"upper_{label}_requests",
            ]
        )

    return columns


def _annual_columns(config: ARIMAConfig) -> list[str]:

    columns = [
        "target_year",
        "months_forecast",
        "forecast_requests",
        "forecast_average_daily_requests",
        "peak_forecast_month",
        "lowest_forecast_month",
        "interval_method",
    ]

    for level in config.forecast_confidence_levels:
        label = int(round(level * 100))
        columns.extend(
            [
                f"lower_{label}_requests",
                f"upper_{label}_requests",
            ]
        )

    return columns


def _model_summary_rows(
    candidates: pd.DataFrame,
) -> list[list[str]]:

    if candidates.empty:
        return []

    eligible = candidates.sort_values(
        ["success", "validation_smape_pct", "validation_mae"],
        ascending=[False, True, True],
    ).head(10)

    rows = []

    for _, row in eligible.iterrows():
        rows.append(
            [
                row["model_name"],
                row["window_name"],
                row["transform"] if pd.notna(row["transform"]) else "-",
                format_number(row["validation_mae"]),
                format_number(row["validation_rmse"]),
                format_percent(row["validation_smape_pct"]),
            ]
        )

    return rows


def render_report_zh(
    results: dict[str, Any],
    config: ARIMAConfig,
    elapsed_seconds: float,
) -> str:

    quality = results["quality"]
    selected = results["selected"]
    lines = [
        "# NYC 311 月度 ARIMA/SARIMA 预测分析",
        "",
        "> 本报告将 SARIMA 作为描述性时序分析的补充预测。",
        "",
        "## 1. 数据范围",
        "",
        f"- Direction 2 输入：`{config.input_dir.resolve()}`",
        f"- 数据快照日期：`{config.snapshot_date.isoformat()}`",
        f"- 数据开始日期：`{quality['data_start_date']}`",
        f"- 数据结束日期：`{quality['data_end_date']}`",
        f"- Direction 2 行数：{quality['rows_read']:,}",
        f"- 可用于建模的完整月份：{quality['complete_model_months']}",
        f"- 最少历史月份要求：{quality['minimum_history_months']}",
        f"- 历史长度是否足够：{quality['history_is_sufficient']}",
        f"- 缺失月份：{quality['missing_months_between_coverage']}",
        f"- 运行时间：{elapsed_seconds:.2f} 秒",
        "",
    ]

    if not selected.get("selected"):
        lines.extend(
            [
                "## 2. 预测未执行",
                "",
                f"原因：`{selected.get('reason', 'unknown')}`",
                "",
                "没有足够的完整月度数据，因此没有强行拟合 ARIMA。",
                "",
            ]
        )
        return "\n".join(lines)

    lines.extend(
        [
            "## 2. 平稳性与季节性检验",
            "",
        ]
    )

    for _, row in results["stationarity_tests"].iterrows():
        lines.append(
            f"- **{row['variant']}**："
            f"ADF p={format_number(row['adf_pvalue'], 4)}；"
            f"KPSS p={format_number(row['kpss_pvalue'], 4)}"
        )

    lines.extend(
        [
            "",
            "ADF 低 p 值支持平稳；KPSS 高 p 值支持平稳。"
            "检验只用于辅助模型选择。",
            "",
            "## 3. 模型验证",
            "",
            "验证按时间顺序使用最后 12 个完整月份，不随机打乱。",
            "",
        ]
    )

    model_rows = _model_summary_rows(results["candidates"])
    lines.extend(
        markdown_table(
            [
                "模型",
                "训练窗口",
                "变换",
                "验证 MAE",
                "验证 RMSE",
                "验证 sMAPE",
            ],
            model_rows,
        )
    )

    lines.extend(
        [
            "",
            "## 4. 被选模型",
            "",
            f"- 方法：`{selected['model_family']}`",
            f"- 模型：`{selected['model_name']}`",
            f"- 训练窗口：`{selected['window_name']}`",
            f"- 变换：`{selected.get('transform') or 'none'}`",
            f"- MAE：{format_number(selected.get('validation_mae'))}",
            f"- RMSE：{format_number(selected.get('validation_rmse'))}",
            f"- sMAPE：{format_percent(selected.get('validation_smape_pct'))}",
            (
                "- 收敛警告：无"
                if not selected.get("convergence_warning")
                else "- 收敛警告：是，解读预测时需谨慎"
            ),
            "",
        ]
    )

    backtest = results["backtest"]

    if not backtest.empty:
        lines.extend(
            [
                "滚动回测结果：",
                "",
            ]
        )
        lines.extend(
            markdown_table(
                ["Fold", "训练结束", "验证区间", "MAE", "RMSE", "sMAPE"],
                [
                    [
                        int(row["fold"]),
                        str(pd.Timestamp(row["training_end"]).date()),
                        (
                            f"{pd.Timestamp(row['validation_start']).date()}"
                            " to "
                            f"{pd.Timestamp(row['validation_end']).date()}"
                        ),
                        format_number(row["mae"]),
                        format_number(row["rmse"]),
                        format_percent(row["smape_pct"]),
                    ]
                    for _, row in backtest.iterrows()
                ],
            )
        )

    lines.extend(
        [
            "",
            "## 5. 预测结果",
            "",
        ]
    )

    forecast = results["forecast_monthly"]
    lines.extend(
        markdown_table(
            [
                "月份",
                "预测日均请求",
                "预测请求量",
                "80% 请求量区间",
                "95% 请求量区间",
            ],
            [
                [
                    row["month"],
                    format_number(
                        row["forecast_daily_average_requests"]
                    ),
                    format_number(row["forecast_requests"], 0),
                    (
                        f"{format_number(row.get('lower_80_requests'), 0)}"
                        " – "
                        f"{format_number(row.get('upper_80_requests'), 0)}"
                    ),
                    (
                        f"{format_number(row.get('lower_95_requests'), 0)}"
                        " – "
                        f"{format_number(row.get('upper_95_requests'), 0)}"
                    ),
                ]
                for _, row in forecast.iterrows()
                if int(row["month"].split("-")[0])
                == selected["forecast_target_year"]
            ],
        )
    )

    annual = results["forecast_annual"].iloc[0]
    lines.extend(
        [
            "",
            f"预计 {int(annual['target_year'])} 年请求量："
            f"**{format_number(annual['forecast_requests'], 0)}**。",
            "",
            f"- 预计最高月份：`{annual['peak_forecast_month']}`",
            f"- 预计最低月份：`{annual['lowest_forecast_month']}`",
            (
                "- 预计 80% 年度区间："
                f"{format_number(annual.get('lower_80_requests'), 0)}"
                " – "
                f"{format_number(annual.get('upper_80_requests'), 0)}"
            ),
            (
                "- 预计 95% 年度区间："
                f"{format_number(annual.get('lower_95_requests'), 0)}"
                " – "
                f"{format_number(annual.get('upper_95_requests'), 0)}"
            ),
            "",
            "年度区间通过月度区间求和得到，属于近似区间，"
            "没有考虑所有月份预测误差之间的完整联合分布。",
            "",
            "## 6. 限制",
            "",
            "- ARIMA 假设历史模式会在未来延续，无法自动反映政策或外部事件变化。",
            "- 2020–2021 年数据可能改变模型参数，因此与 2022 年后训练窗口进行比较。",
            "- 如果季节朴素基线优于 SARIMA，系统会选择基线而不是强行使用 SARIMA。",
            "- 预测是请求数量趋势，不等同于处理效果或政策效果预测。",
            "",
        ]
    )

    return "\n".join(lines)


def render_report_en(
    results: dict[str, Any],
    config: ARIMAConfig,
    elapsed_seconds: float,
) -> str:

    quality = results["quality"]
    selected = results["selected"]
    lines = [
        "# NYC 311 Monthly ARIMA/SARIMA Forecast",
        "",
        "> SARIMA is a supplementary forecast to the descriptive temporal analysis.",
        "",
        "## 1. Data Range",
        "",
        f"- Direction 2 input: `{config.input_dir.resolve()}`",
        f"- Snapshot date: `{config.snapshot_date.isoformat()}`",
        f"- Data start: `{quality['data_start_date']}`",
        f"- Data end: `{quality['data_end_date']}`",
        f"- Direction 2 rows: {quality['rows_read']:,}",
        f"- Complete months available for modeling: {quality['complete_model_months']}",
        f"- Minimum required history: {quality['minimum_history_months']}",
        f"- History sufficient: {quality['history_is_sufficient']}",
        f"- Missing months: {quality['missing_months_between_coverage']}",
        f"- Runtime: {elapsed_seconds:.2f} seconds",
        "",
    ]

    if not selected.get("selected"):
        lines.extend(
            [
                "## 2. Forecast Not Run",
                "",
                f"Reason: `{selected.get('reason', 'unknown')}`",
                "",
                "There is not enough complete monthly history to fit ARIMA.",
                "",
            ]
        )
        return "\n".join(lines)

    lines.extend(
        [
            "## 2. Stationarity Checks",
            "",
        ]
    )

    for _, row in results["stationarity_tests"].iterrows():
        lines.append(
            f"- **{row['variant']}**: "
            f"ADF p={format_number(row['adf_pvalue'], 4)}; "
            f"KPSS p={format_number(row['kpss_pvalue'], 4)}"
        )

    lines.extend(
        [
            "",
            "## 3. Time-Ordered Validation",
            "",
            "The final 12 complete months are used for validation.",
            "",
        ]
    )

    lines.extend(
        markdown_table(
            [
                "Model",
                "Window",
                "Transform",
                "MAE",
                "RMSE",
                "sMAPE",
            ],
            _model_summary_rows(results["candidates"]),
        )
    )

    lines.extend(
        [
            "",
            "## 4. Selected Model",
            "",
            f"- Family: `{selected['model_family']}`",
            f"- Model: `{selected['model_name']}`",
            f"- Window: `{selected['window_name']}`",
            f"- Transform: `{selected.get('transform') or 'none'}`",
            f"- MAE: {format_number(selected.get('validation_mae'))}",
            f"- RMSE: {format_number(selected.get('validation_rmse'))}",
            f"- sMAPE: {format_percent(selected.get('validation_smape_pct'))}",
            (
                "- Convergence warning: none"
                if not selected.get("convergence_warning")
                else "- Convergence warning: yes; interpret forecasts cautiously"
            ),
            "",
        ]
    )

    backtest = results["backtest"]

    if not backtest.empty:
        lines.extend(
            [
                "Rolling backtest:",
                "",
            ]
        )
        lines.extend(
            markdown_table(
                ["Fold", "Training end", "Validation", "MAE", "RMSE", "sMAPE"],
                [
                    [
                        int(row["fold"]),
                        str(pd.Timestamp(row["training_end"]).date()),
                        (
                            f"{pd.Timestamp(row['validation_start']).date()}"
                            " to "
                            f"{pd.Timestamp(row['validation_end']).date()}"
                        ),
                        format_number(row["mae"]),
                        format_number(row["rmse"]),
                        format_percent(row["smape_pct"]),
                    ]
                    for _, row in backtest.iterrows()
                ],
            )
        )

    lines.extend(
        [
            "",
            "## 5. Forecast",
            "",
        ]
    )

    forecast = results["forecast_monthly"]
    lines.extend(
        markdown_table(
            [
                "Month",
                "Forecast daily average",
                "Forecast requests",
                "80% range",
                "95% range",
            ],
            [
                [
                    row["month"],
                    format_number(
                        row["forecast_daily_average_requests"]
                    ),
                    format_number(row["forecast_requests"], 0),
                    (
                        f"{format_number(row.get('lower_80_requests'), 0)}"
                        " - "
                        f"{format_number(row.get('upper_80_requests'), 0)}"
                    ),
                    (
                        f"{format_number(row.get('lower_95_requests'), 0)}"
                        " - "
                        f"{format_number(row.get('upper_95_requests'), 0)}"
                    ),
                ]
                for _, row in forecast.iterrows()
                if int(row["month"].split("-")[0])
                == selected["forecast_target_year"]
            ],
        )
    )

    annual = results["forecast_annual"].iloc[0]
    lines.extend(
        [
            "",
            f"Forecast total for {int(annual['target_year'])}: "
            f"**{format_number(annual['forecast_requests'], 0)} requests**.",
            "",
            f"- Peak month: `{annual['peak_forecast_month']}`",
            f"- Lowest month: `{annual['lowest_forecast_month']}`",
            (
                "- Approximate 80% annual interval: "
                f"{format_number(annual.get('lower_80_requests'), 0)}"
                " - "
                f"{format_number(annual.get('upper_80_requests'), 0)}"
            ),
            (
                "- Approximate 95% annual interval: "
                f"{format_number(annual.get('lower_95_requests'), 0)}"
                " - "
                f"{format_number(annual.get('upper_95_requests'), 0)}"
            ),
            "",
            "The annual interval sums monthly intervals and therefore does "
            "not represent the full joint predictive distribution.",
            "",
            "## 6. Limitations",
            "",
            "- ARIMA assumes persistence of historical patterns.",
            "- Policy changes and external events are not modeled.",
            "- A seasonal naive baseline may be selected if it outperforms SARIMA.",
            "- The forecast concerns request volume, not policy effectiveness.",
            "",
        ]
    )

    return "\n".join(lines)


def write_arima_outputs(
    results: dict[str, Any],
    config: ARIMAConfig,
    elapsed_seconds: float,
) -> dict[str, Path]:

    output_dir = config.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)

    write_json_atomic(
        output_dir / "arima_data_quality.json",
        {
            **results["quality"],
            "stationarity_summary": results["stationarity_summary"],
        },
    )

    forecast_columns = _forecast_columns(config)
    annual_columns = _annual_columns(config)

    for filename, result_key in TABLE_OUTPUTS.items():
        dataframe = results[result_key]

        if result_key == "forecast_monthly" and dataframe.empty:
            dataframe = pd.DataFrame(columns=forecast_columns)
        elif result_key == "forecast_annual" and dataframe.empty:
            dataframe = pd.DataFrame(columns=annual_columns)

        write_csv_atomic(output_dir / filename, dataframe)

    write_json_atomic(
        output_dir / "arima_selected_model.json",
        results["selected"],
    )

    report_zh = output_dir / "arima_forecast_report.md"
    report_en = output_dir / "arima_forecast_report_en.md"
    write_text_atomic(
        report_zh,
        render_report_zh(results, config, elapsed_seconds),
    )
    write_text_atomic(
        report_en,
        render_report_en(results, config, elapsed_seconds),
    )

    manifest = {
        "analysis": "NYC 311 4.3.2 SARIMA forecast",
        "input_dir": str(config.input_dir.resolve()),
        "output_dir": str(output_dir.resolve()),
        "snapshot_date": config.snapshot_date.isoformat(),
        "target_year": config.target_year,
        "minimum_history_months": config.minimum_history_months,
        "validation_months": config.validation_months,
        "rolling_folds": config.rolling_folds,
        "candidate_models": [
            {
                "name": name,
                "order": list(order),
                "seasonal_order": list(seasonal_order),
            }
            for name, order, seasonal_order in config.candidate_models
        ],
        "transformations": list(config.transformations),
        "elapsed_seconds": elapsed_seconds,
        "generated_at": datetime.now(
            timezone.utc
        ).astimezone().isoformat(timespec="seconds"),
        "output_files": list(OUTPUT_FILES),
    }

    write_json_atomic(
        output_dir / "arima_manifest.json",
        manifest,
    )

    return {
        "report_zh": report_zh,
        "report_en": report_en,
        "selected_model": output_dir / "arima_selected_model.json",
        "manifest": output_dir / "arima_manifest.json",
    }
