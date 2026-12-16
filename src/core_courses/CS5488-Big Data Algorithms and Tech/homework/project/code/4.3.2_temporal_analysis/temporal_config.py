"""Fixed configuration and output schema for 4.3.2 temporal analysis."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path


REQUIRED_COLUMNS = (
    "unique_key",
    "complaint_type",
    "agency",
    "borough_clean",
    "created_date",
)

WEEKDAY_ORDER = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)

HOUR_ORDER = tuple(range(24))
MONTH_ORDER = tuple(range(1, 13))


@dataclass(frozen=True)
class TemporalConfig:
    """Parameters that affect temporal analysis results."""

    input_dir: Path
    output_dir: Path
    snapshot_date: date
    batch_size: int = 100_000
    top_n_complaints: int = 10
    rolling_window_days: int = 30
    minimum_baseline_days: int = 14
    robust_z_threshold: float = 3.5
    high_demand_ratio: float = 1.5

    def validate(self) -> None:

        if self.batch_size <= 0:
            raise ValueError("batch_size must be positive")

        if self.top_n_complaints <= 0:
            raise ValueError("top_n_complaints must be positive")

        if self.rolling_window_days <= 1:
            raise ValueError("rolling_window_days must be greater than one")

        if not 1 <= self.minimum_baseline_days <= self.rolling_window_days:
            raise ValueError(
                "minimum_baseline_days must be within the rolling window"
            )


OUTPUT_FILES = (
    "temporal_coverage_summary.json",
    "temporal_data_quality.json",
    "temporal_monthly_coverage.csv",
    "temporal_yearly_counts.csv",
    "temporal_daily_trend.csv",
    "temporal_monthly_trend.csv",
    "temporal_yoy_same_period.csv",
    "temporal_month_of_year_profile.csv",
    "temporal_year_month_heatmap.csv",
    "temporal_weekday_profile.csv",
    "temporal_workday_weekend_comparison.csv",
    "temporal_hour_profile.csv",
    "temporal_weekday_hour_heatmap.csv",
    "temporal_peak_hours.csv",
    "temporal_top_complaint_monthly.csv",
    "temporal_top_complaint_seasonal_profile.csv",
    "temporal_complaint_month_heatmap.csv",
    "temporal_high_demand_days.csv",
    "temporal_analysis_report.md",
    "temporal_analysis_report_en.md",
    "temporal_manifest.json",
)
