"""Configuration for the 4.3.2 SARIMA forecasting module."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path


REQUIRED_COLUMNS = ("unique_key", "created_date")

SEASONAL_PERIOD = 12

# Compact low-order candidate set. Large automatic order searches are avoided
# because monthly data contains fewer than 100 observations in this project.
CANDIDATE_MODELS = (
    ("SARIMA_111_011", (1, 1, 1), (0, 1, 1, 12)),
    ("SARIMA_011_011", (0, 1, 1), (0, 1, 1, 12)),
    ("SARIMA_110_010", (1, 1, 0), (0, 1, 0, 12)),
    ("SARIMA_111_111", (1, 1, 1), (1, 1, 1, 12)),
)

TRANSFORMS = ("raw", "log1p")


@dataclass(frozen=True)
class ARIMAConfig:
    """Inputs and model-search settings for ARIMA forecasting."""

    input_dir: Path
    output_dir: Path
    snapshot_date: date
    target_year: int | None = None
    batch_size: int = 100_000
    minimum_history_months: int = 36
    validation_months: int = 12
    rolling_folds: int = 3
    recent_window_months: int = 60
    seasonal_period: int = SEASONAL_PERIOD
    forecast_confidence_levels: tuple[float, ...] = (0.8, 0.95)
    fit_max_iterations: int = 200
    candidate_models: tuple = CANDIDATE_MODELS
    transformations: tuple[str, ...] = TRANSFORMS
    post_anomaly_start: date = date(2022, 1, 1)

    def validate(self) -> None:

        if self.batch_size <= 0:
            raise ValueError("batch_size must be positive")

        if self.minimum_history_months < 24:
            raise ValueError(
                "minimum_history_months must be at least 24"
            )

        if self.validation_months < 6:
            raise ValueError(
                "validation_months must be at least six"
            )

        if self.rolling_folds < 1:
            raise ValueError("rolling_folds must be at least one")

        if self.recent_window_months < 24:
            raise ValueError(
                "recent_window_months must be at least 24"
            )

        if self.seasonal_period != 12:
            raise ValueError(
                "This project uses monthly data with seasonality 12"
            )

        if any(not 0 < level < 1 for level in self.forecast_confidence_levels):
            raise ValueError(
                "confidence levels must be between zero and one"
            )

        if self.fit_max_iterations <= 0:
            raise ValueError("fit_max_iterations must be positive")

        if not self.candidate_models:
            raise ValueError("at least one candidate model is required")

        if not self.transformations:
            raise ValueError("at least one transformation is required")

        invalid_transforms = set(self.transformations) - {
            "raw",
            "log1p",
        }

        if invalid_transforms:
            raise ValueError(
                f"unsupported transformations: {sorted(invalid_transforms)}"
            )


OUTPUT_FILES = (
    "arima_monthly_series.csv",
    "arima_data_quality.json",
    "arima_stationarity_tests.csv",
    "arima_acf_pacf.csv",
    "arima_model_candidates.csv",
    "arima_backtest_metrics.csv",
    "arima_residual_diagnostics.csv",
    "arima_forecast_monthly.csv",
    "arima_forecast_annual.csv",
    "arima_selected_model.json",
    "arima_forecast_report.md",
    "arima_forecast_report_en.md",
    "arima_manifest.json",
)
