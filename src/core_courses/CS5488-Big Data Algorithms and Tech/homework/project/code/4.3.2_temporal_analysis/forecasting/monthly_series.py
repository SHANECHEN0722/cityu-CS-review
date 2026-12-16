"""Build complete monthly request series from Direction 2 data."""

from __future__ import annotations

from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd
import pyarrow.dataset as ds

from arima_config import ARIMAConfig, REQUIRED_COLUMNS


def resolve_temporal_path(path: Path) -> Path:

    if (path / "direction_2_temporal").is_dir():
        return path / "direction_2_temporal"

    return path


def build_monthly_series(
    config: ARIMAConfig,
) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    """Return complete model series, full monthly coverage, and quality data."""

    config.validate()
    input_path = resolve_temporal_path(config.input_dir)

    if not input_path.exists():
        raise FileNotFoundError(input_path)

    dataset = ds.dataset(str(input_path), format="parquet")
    missing = [
        column
        for column in REQUIRED_COLUMNS
        if column not in dataset.schema.names
    ]

    if missing:
        raise ValueError(
            "Direction 2 is missing fields: " + ", ".join(missing)
        )

    expected_rows = dataset.count_rows()
    monthly_counts: Counter[str, int] = Counter()
    rows_read = 0
    invalid_created = 0
    future_created = 0
    missing_unique_key = 0
    duplicate_within_batch = 0
    min_date: date | None = None
    max_date: date | None = None

    scanner = dataset.scanner(
        columns=list(REQUIRED_COLUMNS),
        batch_size=config.batch_size,
    )

    for batch in scanner.to_batches():
        dataframe = batch.to_pandas()
        rows_read += len(dataframe)

        created = pd.to_datetime(
            dataframe["created_date"],
            errors="coerce",
        )

        if isinstance(created.dtype, pd.DatetimeTZDtype):
            created = created.dt.tz_localize(None)

        invalid_mask = created.isna()
        invalid_created += int(invalid_mask.sum())
        missing_unique_key += int(
            dataframe["unique_key"].isna().sum()
        )
        duplicate_within_batch += int(
            dataframe["unique_key"].duplicated(keep=False).sum()
        )

        snapshot_timestamp = pd.Timestamp(config.snapshot_date.isoformat())
        future_mask = created.dt.normalize() > snapshot_timestamp
        future_created += int(future_mask.sum())

        valid = created.notna() & ~future_mask
        valid_dates = created.loc[valid]

        if valid_dates.empty:
            continue

        batch_min = valid_dates.min().date()
        batch_max = valid_dates.max().date()
        min_date = batch_min if min_date is None else min(min_date, batch_min)
        max_date = batch_max if max_date is None else max(max_date, batch_max)

        months = valid_dates.dt.strftime("%Y-%m")

        for month, count in months.value_counts().items():
            monthly_counts[str(month)] += int(count)

    if rows_read != expected_rows:
        raise RuntimeError(
            f"Monthly series row count mismatch: "
            f"{rows_read:,} != {expected_rows:,}"
        )

    if min_date is None or max_date is None:
        raise RuntimeError("No valid created_date values were found")

    coverage_start = pd.Period(min_date, freq="M")
    coverage_end = pd.Period(config.snapshot_date, freq="M")
    monthly_rows = []

    for month_period in pd.period_range(
        coverage_start,
        coverage_end,
        freq="M",
    ):
        month_start = month_period.start_time.date()
        month_end = month_period.end_time.date()
        observed_start = max(month_start, min_date)
        observed_end = min(month_end, config.snapshot_date)
        observed_days = max(0, (observed_end - observed_start).days + 1)
        year_month = month_period.strftime("%Y-%m")
        request_count = int(monthly_counts.get(year_month, 0))
        complete = (
            observed_start == month_start
            and observed_end == month_end
        )
        missing_month = complete and request_count == 0

        monthly_rows.append(
            {
                "month": month_start,
                "year_month": year_month,
                "request_count": request_count,
                "days_in_period": observed_days,
                "days_in_month": month_period.days_in_month,
                "daily_average_requests": (
                    request_count / observed_days
                    if observed_days
                    else None
                ),
                "is_complete_month": complete,
                "is_missing_month": missing_month,
            }
        )

    monthly_coverage = pd.DataFrame(monthly_rows)
    complete = monthly_coverage.loc[
        monthly_coverage["is_complete_month"]
        & ~monthly_coverage["is_missing_month"]
    ].copy()

    complete["month"] = pd.to_datetime(complete["month"])
    complete = complete.sort_values("month").reset_index(drop=True)

    if not complete.empty:
        expected_periods = pd.period_range(
            pd.Period(complete["month"].min(), freq="M"),
            pd.Period(complete["month"].max(), freq="M"),
            freq="M",
        )
        complete_periods = set(
            complete["month"].dt.to_period("M")
        )
        missing_count = sum(
            period not in complete_periods
            for period in expected_periods
        )
    else:
        missing_count = 0

    quality = {
        "snapshot_date": config.snapshot_date.isoformat(),
        "rows_read": rows_read,
        "invalid_created_date": invalid_created,
        "created_after_snapshot_date": future_created,
        "missing_unique_key": missing_unique_key,
        "duplicate_unique_key_within_batch": duplicate_within_batch,
        "data_start_date": min_date.isoformat(),
        "data_end_date": max_date.isoformat(),
        "monthly_periods_examined": len(monthly_coverage),
        "complete_model_months": len(complete),
        "partial_or_empty_months": int(
            (~monthly_coverage["is_complete_month"]).sum()
        ),
        "missing_months_between_coverage": missing_count,
        "minimum_history_months": config.minimum_history_months,
        "history_is_sufficient": (
            len(complete) >= config.minimum_history_months
        ),
    }

    return complete, monthly_coverage, quality
