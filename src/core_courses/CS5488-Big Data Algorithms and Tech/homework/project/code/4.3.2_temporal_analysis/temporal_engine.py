"""Streaming aggregation engine for NYC 311 temporal features."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pyarrow.dataset as ds

from temporal_config import (
    HOUR_ORDER,
    MONTH_ORDER,
    REQUIRED_COLUMNS,
    WEEKDAY_ORDER,
    TemporalConfig,
)


def resolve_temporal_path(path: Path) -> Path:

    if (path / "direction_2_temporal").is_dir():
        return path / "direction_2_temporal"

    return path


def percentage(numerator: int | float, denominator: int | float):

    if denominator == 0:
        return None

    return numerator / denominator * 100.0


def _add_counter(counter: Counter, values: pd.Series) -> None:

    for key, count in values.value_counts(dropna=True).items():
        counter[key] += int(count)


class TemporalAccumulator:
    """Accumulate all time aggregations in one pass over Direction 2."""

    def __init__(self, config: TemporalConfig):
        config.validate()
        self.config = config

        self.rows_read = 0
        self.rows_used = 0
        self.batch_count = 0
        self.quality: Counter = Counter()

        self.daily_counts: Counter[date, int] = Counter()
        self.monthly_counts: Counter[str, int] = Counter()
        self.yearly_counts: Counter[int, int] = Counter()
        self.weekday_counts: Counter[str, int] = Counter()
        self.hour_counts: Counter[int, int] = Counter()
        self.weekday_hour_counts: Counter[
            tuple[str, int],
            int,
        ] = Counter()
        self.complaint_counts: Counter[str, int] = Counter()
        self.complaint_month_counts: Counter[
            tuple[str, str],
            int,
        ] = Counter()

        self.date_complaint_counts = defaultdict(Counter)
        self.date_agency_counts = defaultdict(Counter)
        self.date_borough_counts = defaultdict(Counter)

    def process_batch(self, raw_df: pd.DataFrame) -> None:

        if raw_df.empty:
            return

        missing_columns = [
            column
            for column in REQUIRED_COLUMNS
            if column not in raw_df.columns
        ]

        if missing_columns:
            raise ValueError(
                "Direction 2 is missing fields: "
                + ", ".join(missing_columns)
            )

        self.batch_count += 1
        self.rows_read += len(raw_df)

        df = raw_df[list(REQUIRED_COLUMNS)].copy()
        created = pd.to_datetime(
            df["created_date"],
            errors="coerce",
        )

        if isinstance(created.dtype, pd.DatetimeTZDtype):
            # Keep local wall-clock time; do not shift hours by UTC conversion.
            created = created.dt.tz_localize(None)

        invalid_created = created.isna()
        self.quality["invalid_or_missing_created_date"] += int(
            invalid_created.sum()
        )

        unique_key = df["unique_key"]
        self.quality["missing_unique_key"] += int(
            unique_key.isna().sum()
        )
        self.quality["duplicate_unique_key_within_batch"] += int(
            unique_key.duplicated(keep=False).sum()
        )

        for column in (
            "complaint_type",
            "agency",
            "borough_clean",
        ):
            text = (
                df[column]
                .astype("string")
                .str.strip()
                .replace("", pd.NA)
            )
            self.quality[f"missing_{column}"] += int(text.isna().sum())
            df[column] = text.fillna("(Missing)")

        df["_created"] = created
        df["_date"] = created.dt.normalize()

        future = df["_date"] > pd.Timestamp(
            self.config.snapshot_date.isoformat()
        )
        self.quality["created_after_snapshot_date"] += int(future.sum())

        valid = created.notna() & ~future
        df = df.loc[valid].copy()

        if df.empty:
            return

        self.rows_used += len(df)

        df["_year"] = df["_created"].dt.year
        df["_month"] = df["_created"].dt.month
        df["_year_month"] = df["_created"].dt.strftime("%Y-%m")
        df["_weekday"] = df["_created"].dt.day_name()
        df["_hour"] = df["_created"].dt.hour
        df["_date_key"] = df["_date"].dt.date

        _add_counter(self.daily_counts, df["_date_key"])
        _add_counter(self.monthly_counts, df["_year_month"])
        _add_counter(self.yearly_counts, df["_year"])
        _add_counter(self.weekday_counts, df["_weekday"])
        _add_counter(self.hour_counts, df["_hour"])
        _add_counter(
            self.complaint_counts,
            df["complaint_type"],
        )

        weekday_hour = (
            df["_weekday"].astype(str)
            + "|"
            + df["_hour"].astype(str)
        )

        for key, count in weekday_hour.value_counts().items():
            weekday, hour_text = key.split("|", 1)
            self.weekday_hour_counts[
                (weekday, int(hour_text))
            ] += int(count)

        complaint_month = df.groupby(
            ["complaint_type", "_year_month"],
            observed=True,
        ).size()

        for (complaint, month), count in complaint_month.items():
            self.complaint_month_counts[
                (str(complaint), str(month))
            ] += int(count)

        date_complaint = df.groupby(
            ["_date_key", "complaint_type"],
            observed=True,
        ).size()

        for (day, complaint), count in date_complaint.items():
            self.date_complaint_counts[day][str(complaint)] += int(count)

        date_agency = df.groupby(
            ["_date_key", "agency"],
            observed=True,
        ).size()

        for (day, agency), count in date_agency.items():
            self.date_agency_counts[day][str(agency)] += int(count)

        date_borough = df.groupby(
            ["_date_key", "borough_clean"],
            observed=True,
        ).size()

        for (day, borough), count in date_borough.items():
            self.date_borough_counts[day][str(borough)] += int(count)

    def build_results(self) -> dict[str, Any]:

        if not self.daily_counts:
            raise RuntimeError("No valid created_date values were found")

        period_start = min(self.daily_counts)
        period_end = max(self.daily_counts)
        all_dates = pd.date_range(period_start, period_end, freq="D")

        daily = pd.DataFrame(
            {
                "date": all_dates,
            }
        )
        daily["request_count"] = [
            int(self.daily_counts.get(day.date(), 0))
            for day in all_dates
        ]
        daily["moving_average_7d"] = (
            daily["request_count"]
            .rolling(7, min_periods=1)
            .mean()
        )
        daily["moving_average_30d"] = (
            daily["request_count"]
            .rolling(30, min_periods=1)
            .mean()
        )

        monthly_rows = []
        period_index = pd.period_range(
            period_start,
            period_end,
            freq="M",
        )

        for month_period in period_index:
            month_start = month_period.start_time.date()
            month_end = month_period.end_time.date()
            covered_start = max(month_start, period_start)
            covered_end = min(month_end, period_end)
            observed_days = (covered_end - covered_start).days + 1
            month_key = month_period.strftime("%Y-%m")
            request_count = int(self.monthly_counts.get(month_key, 0))
            complete = (
                covered_start == month_start
                and covered_end == month_end
            )

            monthly_rows.append(
                {
                    "year": month_period.year,
                    "month": month_period.month,
                    "year_month": month_key,
                    "request_count": request_count,
                    "observed_days": observed_days,
                    "daily_average_requests": (
                        request_count / observed_days
                    ),
                    "is_complete_month": complete,
                }
            )

        monthly = pd.DataFrame(monthly_rows)

        yearly_rows = []

        for year in range(period_start.year, period_end.year + 1):
            year_start = max(date(year, 1, 1), period_start)
            year_end = min(date(year, 12, 31), period_end)
            observed_days = (year_end - year_start).days + 1
            request_count = int(self.yearly_counts.get(year, 0))

            yearly_rows.append(
                {
                    "year": year,
                    "request_count": request_count,
                    "observed_days": observed_days,
                    "daily_average_requests": (
                        request_count / observed_days
                    ),
                    "is_complete_year": (
                        year_start == date(year, 1, 1)
                        and year_end == date(year, 12, 31)
                    ),
                }
            )

        yearly = pd.DataFrame(yearly_rows)

        yoy = self._build_same_period_yoy(
            period_start,
            period_end,
        )

        complete_months = monthly.loc[
            monthly["is_complete_month"]
        ]

        seasonal_rows = []
        total_complete_requests = int(
            complete_months["request_count"].sum()
        )
        total_complete_days = int(
            complete_months["observed_days"].sum()
        )
        overall_daily_average = (
            total_complete_requests / total_complete_days
            if total_complete_days
            else None
        )

        for month_number in MONTH_ORDER:
            month_data = complete_months.loc[
                complete_months["month"] == month_number
            ]
            request_count = int(month_data["request_count"].sum())
            observed_days = int(month_data["observed_days"].sum())
            daily_average = (
                request_count / observed_days
                if observed_days
                else None
            )

            seasonal_rows.append(
                {
                    "month_of_year": month_number,
                    "request_count_complete_months": request_count,
                    "observed_days_complete_months": observed_days,
                    "daily_average_requests": daily_average,
                    "seasonal_index": (
                        daily_average / overall_daily_average
                        if (
                            daily_average is not None
                            and overall_daily_average
                        )
                        else None
                    ),
                }
            )

        seasonal = pd.DataFrame(seasonal_rows)

        period_days_by_weekday = Counter(
            day.strftime("%A") for day in all_dates
        )
        weekday_rows = []
        total_requests = int(daily["request_count"].sum())

        for weekday in WEEKDAY_ORDER:
            observed_days = period_days_by_weekday[weekday]
            request_count = int(self.weekday_counts.get(weekday, 0))
            weekday_rows.append(
                {
                    "day_of_week": weekday,
                    "request_count": request_count,
                    "observed_days": observed_days,
                    "daily_average_requests": (
                        request_count / observed_days
                        if observed_days
                        else None
                    ),
                    "share_of_total_requests_pct": percentage(
                        request_count,
                        total_requests,
                    ),
                }
            )

        weekday = pd.DataFrame(weekday_rows)

        weekday_days = sum(
            period_days_by_weekday[name]
            for name in WEEKDAY_ORDER[:5]
        )
        weekend_days = sum(
            period_days_by_weekday[name]
            for name in WEEKDAY_ORDER[5:]
        )
        weekday_requests = sum(
            int(self.weekday_counts.get(name, 0))
            for name in WEEKDAY_ORDER[:5]
        )
        weekend_requests = sum(
            int(self.weekday_counts.get(name, 0))
            for name in WEEKDAY_ORDER[5:]
        )
        weekday_average = (
            weekday_requests / weekday_days
            if weekday_days
            else None
        )
        weekend_average = (
            weekend_requests / weekend_days
            if weekend_days
            else None
        )

        workday_weekend = pd.DataFrame(
            [
                {
                    "workday_requests": weekday_requests,
                    "workday_days": weekday_days,
                    "workday_daily_average": weekday_average,
                    "weekend_requests": weekend_requests,
                    "weekend_days": weekend_days,
                    "weekend_daily_average": weekend_average,
                    "weekend_to_workday_ratio": (
                        weekend_average / weekday_average
                        if weekday_average
                        else None
                    ),
                }
            ]
        )

        observed_days_total = len(all_dates)
        hour_rows = []

        for hour in HOUR_ORDER:
            request_count = int(self.hour_counts.get(hour, 0))
            hour_rows.append(
                {
                    "hour": hour,
                    "request_count": request_count,
                    "average_requests_per_day": (
                        request_count / observed_days_total
                    ),
                    "share_of_total_requests_pct": percentage(
                        request_count,
                        total_requests,
                    ),
                }
            )

        hourly = pd.DataFrame(hour_rows)
        peak_hours = (
            hourly.sort_values(
                "request_count",
                ascending=False,
            )
            .head(3)
            .copy()
        )
        peak_hours.insert(0, "rank", range(1, len(peak_hours) + 1))
        peak_hours["top_3_hour_share_pct"] = percentage(
            peak_hours["request_count"].sum(),
            total_requests,
        )

        weekday_hour_rows = []

        for weekday_name in WEEKDAY_ORDER:
            weekday_total = sum(
                self.weekday_hour_counts.get(
                    (weekday_name, hour),
                    0,
                )
                for hour in HOUR_ORDER
            )
            weekday_day_count = period_days_by_weekday[weekday_name]

            for hour in HOUR_ORDER:
                request_count = int(
                    self.weekday_hour_counts.get(
                        (weekday_name, hour),
                        0,
                    )
                )
                weekday_hour_rows.append(
                    {
                        "day_of_week": weekday_name,
                        "hour": hour,
                        "request_count": request_count,
                        "average_requests_per_weekday": (
                            request_count / weekday_day_count
                            if weekday_day_count
                            else None
                        ),
                        "share_within_weekday_pct": percentage(
                            request_count,
                            weekday_total,
                        ),
                    }
                )

        weekday_hour = pd.DataFrame(weekday_hour_rows)

        top_complaints = [
            complaint
            for complaint, _ in self.complaint_counts.most_common(
                self.config.top_n_complaints
            )
        ]

        complaint_month_rows = []
        month_totals = {
            month: int(self.monthly_counts.get(month, 0))
            for month in monthly["year_month"]
        }

        for month in monthly["year_month"]:
            for complaint in top_complaints:
                count = int(
                    self.complaint_month_counts.get(
                        (complaint, month),
                        0,
                    )
                )
                complaint_month_rows.append(
                    {
                        "year_month": month,
                        "complaint_type": complaint,
                        "request_count": count,
                        "share_of_month_pct": percentage(
                            count,
                            month_totals[month],
                        ),
                    }
                )

            other_count = month_totals[month] - sum(
                int(
                    self.complaint_month_counts.get(
                        (complaint, month),
                        0,
                    )
                )
                for complaint in top_complaints
            )
            complaint_month_rows.append(
                {
                    "year_month": month,
                    "complaint_type": "Other",
                    "request_count": other_count,
                    "share_of_month_pct": percentage(
                        other_count,
                        month_totals[month],
                    ),
                }
            )

        complaint_monthly = pd.DataFrame(complaint_month_rows)

        monthly["month_of_year"] = monthly["month"]
        complete_month_keys = set(
            complete_months["year_month"]
        )

        complaint_seasonal_rows = []

        for complaint in top_complaints:
            complete_total = sum(
                int(
                    self.complaint_month_counts.get(
                        (complaint, month),
                        0,
                    )
                )
                for month in complete_month_keys
            )

            for month_number in MONTH_ORDER:
                month_keys = [
                    key
                    for key in complete_month_keys
                    if pd.Period(key, freq="M").month == month_number
                ]
                count = sum(
                    int(
                        self.complaint_month_counts.get(
                            (complaint, key),
                            0,
                        )
                    )
                    for key in month_keys
                )

                complaint_seasonal_rows.append(
                    {
                        "complaint_type": complaint,
                        "month_of_year": month_number,
                        "complete_month_occurrences": len(month_keys),
                        "request_count": count,
                        "average_requests_per_occurrence": (
                            count / len(month_keys)
                            if month_keys
                            else None
                        ),
                        "within_type_month_share_pct": percentage(
                            count,
                            complete_total,
                        ),
                    }
                )

        complaint_seasonal = pd.DataFrame(
            complaint_seasonal_rows
        )

        complaint_heatmap = complaint_monthly.loc[
            complaint_monthly["complaint_type"] != "Other"
        ].pivot(
            index="year_month",
            columns="complaint_type",
            values="request_count",
        )
        complaint_heatmap = complaint_heatmap.fillna(0).reset_index()

        high_demand_days = self._build_high_demand_days(daily)

        coverage = {
            "snapshot_date": self.config.snapshot_date.isoformat(),
            "data_start_date": period_start.isoformat(),
            "data_end_date": period_end.isoformat(),
            "observed_days": observed_days_total,
            "observed_years": sorted(
                int(year) for year in self.yearly_counts
            ),
            "observed_months": int(len(monthly)),
            "complete_months": int(
                monthly["is_complete_month"].sum()
            ),
            "partial_months": int(
                (~monthly["is_complete_month"]).sum()
            ),
            "total_requests": total_requests,
        }

        quality = {
            **dict(self.quality),
            "rows_read": self.rows_read,
            "rows_used": self.rows_used,
            "batch_count": self.batch_count,
        }

        results = {
            "coverage": coverage,
            "quality": quality,
            "daily_trend": daily,
            "monthly_coverage": monthly,
            "monthly_trend": monthly,
            "yearly_counts": yearly,
            "yoy_same_period": yoy,
            "month_of_year_profile": seasonal,
            "year_month_heatmap": monthly[
                [
                    "year_month",
                    "request_count",
                    "daily_average_requests",
                    "is_complete_month",
                ]
            ],
            "weekday_profile": weekday,
            "workday_weekend": workday_weekend,
            "hour_profile": hourly,
            "weekday_hour_heatmap": weekday_hour,
            "peak_hours": peak_hours,
            "top_complaint_monthly": complaint_monthly,
            "top_complaint_seasonal": complaint_seasonal,
            "complaint_month_heatmap": complaint_heatmap,
            "high_demand_days": high_demand_days,
        }

        validate_results(results)
        return results

    def _build_same_period_yoy(
        self,
        period_start: date,
        period_end: date,
    ) -> pd.DataFrame:

        latest_year = period_end.year
        previous_year = latest_year - 1

        if previous_year < period_start.year:
            latest_count = sum(
                count
                for day, count in self.daily_counts.items()
                if day.year == latest_year
            )
            return pd.DataFrame(
                [
                    {
                        "latest_year": latest_year,
                        "previous_year": previous_year,
                        "cutoff_month_day": (
                            f"{period_end.month:02d}-"
                            f"{period_end.day:02d}"
                        ),
                        "latest_year_requests": latest_count,
                        "previous_year_requests": None,
                        "change_pct": None,
                    }
                ]
            )

        def same_period_count(year: int) -> int:

            cutoff_day = period_end.day
            cutoff_month = period_end.month

            if cutoff_month == 2 and cutoff_day == 29:
                try:
                    date(year, 2, 29)
                except ValueError:
                    cutoff_day = 28

            cutoff = date(year, cutoff_month, cutoff_day)
            start = max(date(year, 1, 1), period_start)

            return sum(
                count
                for day, count in self.daily_counts.items()
                if start <= day <= cutoff
            )

        latest_count = same_period_count(latest_year)
        previous_count = same_period_count(previous_year)

        return pd.DataFrame(
            [
                {
                    "latest_year": latest_year,
                    "previous_year": previous_year,
                    "cutoff_month_day": (
                        f"{period_end.month:02d}-"
                        f"{period_end.day:02d}"
                    ),
                    "latest_year_requests": latest_count,
                    "previous_year_requests": previous_count,
                    "change_pct": (
                        (latest_count - previous_count)
                        / previous_count
                        * 100
                        if previous_count
                        else None
                    ),
                }
            ]
        )

    def _build_high_demand_days(
        self,
        daily: pd.DataFrame,
    ) -> pd.DataFrame:

        counts = daily.set_index("date")["request_count"].astype(float)
        history = counts.shift(1)
        rolling_median = history.rolling(
            self.config.rolling_window_days,
            min_periods=self.config.minimum_baseline_days,
        ).median()
        rolling_mad = history.rolling(
            self.config.rolling_window_days,
            min_periods=self.config.minimum_baseline_days,
        ).apply(
            self._rolling_mad,
            raw=True,
        )

        difference = counts - rolling_median
        robust_z = difference / (1.4826 * rolling_mad)
        robust_z = robust_z.where(
            rolling_mad > 0,
            np.where(difference > 0, np.inf, 0.0),
        )
        ratio = counts / rolling_median.replace(0, np.nan)
        high_demand = (
            rolling_median.notna()
            & (
                (robust_z >= self.config.robust_z_threshold)
                | (ratio >= self.config.high_demand_ratio)
            )
        )

        rows = []

        for day, flag in high_demand.items():
            if not flag:
                continue

            day_key = day.date()
            rows.append(
                {
                    "date": day_key,
                    "request_count": int(counts.loc[day]),
                    "rolling_median_30d": rolling_median.loc[day],
                    "rolling_mad_30d": rolling_mad.loc[day],
                    "robust_z_score": robust_z.loc[day],
                    "count_to_median_ratio": ratio.loc[day],
                    "dominant_complaint_type": self._dominant_value(
                        self.date_complaint_counts[day_key]
                    ),
                    "dominant_agency": self._dominant_value(
                        self.date_agency_counts[day_key]
                    ),
                    "dominant_borough": self._dominant_value(
                        self.date_borough_counts[day_key]
                    ),
                }
            )

        columns = [
            "date",
            "request_count",
            "rolling_median_30d",
            "rolling_mad_30d",
            "robust_z_score",
            "count_to_median_ratio",
            "dominant_complaint_type",
            "dominant_agency",
            "dominant_borough",
        ]

        return pd.DataFrame(rows, columns=columns)

    @staticmethod
    def _dominant_value(counter: Counter) -> str | None:

        if not counter:
            return None

        return counter.most_common(1)[0][0]

    @staticmethod
    def _rolling_mad(values: np.ndarray) -> float:

        clean = values[np.isfinite(values)]

        if clean.size == 0:
            return float("nan")

        median = np.median(clean)
        return float(np.median(np.abs(clean - median)))


def validate_results(results: dict[str, Any]) -> None:
    """Check that every time dimension reconciles to the same request total."""

    total = int(results["coverage"]["total_requests"])
    checks = {
        "daily": int(
            results["daily_trend"]["request_count"].sum()
        ),
        "monthly": int(
            results["monthly_trend"]["request_count"].sum()
        ),
        "yearly": int(
            results["yearly_counts"]["request_count"].sum()
        ),
        "weekday": int(
            results["weekday_profile"]["request_count"].sum()
        ),
        "hour": int(
            results["hour_profile"]["request_count"].sum()
        ),
        "complaint_month": int(
            results["top_complaint_monthly"]["request_count"].sum()
        ),
    }

    mismatches = {
        name: count
        for name, count in checks.items()
        if count != total
    }

    if mismatches:
        raise RuntimeError(
            f"Temporal aggregation reconciliation failed: "
            f"total={total}, checks={mismatches}"
        )


def scan_temporal(config: TemporalConfig) -> tuple[dict[str, Any], int]:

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
    accumulator = TemporalAccumulator(config)
    scanner = dataset.scanner(
        columns=list(REQUIRED_COLUMNS),
        batch_size=config.batch_size,
    )

    for batch in scanner.to_batches():
        accumulator.process_batch(batch.to_pandas())

    if accumulator.rows_read != expected_rows:
        raise RuntimeError(
            "Temporal analysis row count mismatch: "
            f"{accumulator.rows_read:,} != {expected_rows:,}"
        )

    return accumulator.build_results(), expected_rows
