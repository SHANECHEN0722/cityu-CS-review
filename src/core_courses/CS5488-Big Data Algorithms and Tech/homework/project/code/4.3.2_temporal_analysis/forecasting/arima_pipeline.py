"""End-to-end orchestration for 4.3.2 SARIMA forecasting."""

from __future__ import annotations

from typing import Any

import pandas as pd

from arima_config import ARIMAConfig
from modeling import (
    BACKTEST_COLUMNS,
    CANDIDATE_COLUMNS,
    evaluate_candidates,
    forecast_to_target_year,
    rolling_backtest,
)
from monthly_series import build_monthly_series
from stationarity import (
    acf_pacf_table,
    diagnostics_summary,
    series_from_monthly,
    stationarity_tests,
)


def run_arima_analysis(config: ARIMAConfig) -> dict[str, Any]:

    monthly_complete, monthly_coverage, quality = (
        build_monthly_series(config)
    )
    series = (
        series_from_monthly(monthly_complete)
        if not monthly_complete.empty
        else pd.Series(dtype=float)
    )

    tests = stationarity_tests(series)
    diagnostics = diagnostics_summary(tests)
    acf_pacf = acf_pacf_table(series)

    if len(series) < config.minimum_history_months:
        return {
            "monthly_complete": monthly_complete,
            "monthly_coverage": monthly_coverage,
            "quality": quality,
            "stationarity_tests": tests,
            "stationarity_summary": diagnostics,
            "acf_pacf": acf_pacf,
            "candidates": pd.DataFrame(columns=CANDIDATE_COLUMNS),
            "selected": {
                "selected": False,
                "reason": (
                    "insufficient_history: "
                    f"{len(series)} complete months, "
                    f"minimum is {config.minimum_history_months}"
                ),
            },
            "backtest": pd.DataFrame(columns=BACKTEST_COLUMNS),
            "forecast_monthly": pd.DataFrame(),
            "forecast_annual": pd.DataFrame(),
            "residual_diagnostics": pd.DataFrame(
                [{"status": "not_fitted"}]
            ),
            "series": series,
        }

    candidates, best = evaluate_candidates(series, config)

    if best is None:
        return {
            "monthly_complete": monthly_complete,
            "monthly_coverage": monthly_coverage,
            "quality": quality,
            "stationarity_tests": tests,
            "stationarity_summary": diagnostics,
            "acf_pacf": acf_pacf,
            "candidates": candidates,
            "selected": {
                "selected": False,
                "reason": "no_candidate_model_succeeded",
            },
            "backtest": pd.DataFrame(columns=BACKTEST_COLUMNS),
            "forecast_monthly": pd.DataFrame(),
            "forecast_annual": pd.DataFrame(),
            "residual_diagnostics": pd.DataFrame(
                [{"status": "not_fitted"}]
            ),
            "series": series,
        }

    backtest = rolling_backtest(series, best, config)
    forecast_monthly, forecast_annual, residual = (
        forecast_to_target_year(series, best, config)
    )

    best_payload = {
        **best,
        "selected": True,
        "forecast_target_year": int(
            forecast_annual.iloc[0]["target_year"]
        ),
    }

    return {
        "monthly_complete": monthly_complete,
        "monthly_coverage": monthly_coverage,
        "quality": quality,
        "stationarity_tests": tests,
        "stationarity_summary": diagnostics,
        "acf_pacf": acf_pacf,
        "candidates": candidates,
        "selected": best_payload,
        "backtest": backtest,
        "forecast_monthly": forecast_monthly,
        "forecast_annual": forecast_annual,
        "residual_diagnostics": pd.DataFrame([residual]),
        "series": series,
    }
