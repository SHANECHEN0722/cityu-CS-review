"""Shared calculation engine for NYC 311 processing-efficiency analysis.

The engine scans Direction 4 data in batches and computes:
1. completed-request duration statistics;
2. efficiency by complaint type and descriptor;
3. efficiency by Borough, Agency, and Agency x complaint type;
4. pending-request backlog and status consistency.

No cleaning or deduplication is repeated here. Those operations are owned by
the preceding preprocessing stage.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pyarrow.dataset as ds

from efficiency_config import (
    BACKLOG_BIN_LABELS,
    BACKLOG_BIN_EDGES_DAYS,
    BACKLOG_GROUPS,
    DURATION_BIN_EDGES_HOURS,
    DURATION_BIN_LABELS,
    EFFICIENCY_GROUPS,
    REQUIRED_COLUMNS,
    EfficiencyConfig,
    GroupSpec,
)


GROUP_COLUMNS = (
    "complaint_type",
    "descriptor",
    "agency",
    "agency_name",
    "borough_clean",
)


def is_non_missing(series: pd.Series) -> pd.Series:
    """Return a mask for values that are neither null nor blank strings."""

    return (
        series.notna()
        & series.astype("string").str.strip().ne("").fillna(False)
    )


def safe_percentage(numerator: int | float, denominator: int | float):
    """Return a percentage, or None when its denominator is zero."""

    if denominator == 0:
        return None

    return numerator / denominator * 100.0


def quantile_array(
    chunks: list[np.ndarray],
    quantiles: tuple[float, ...],
) -> tuple[np.ndarray, int]:
    """Concatenate stored numeric chunks and compute empirical quantiles."""

    arrays = [chunk for chunk in chunks if chunk.size]

    if not arrays:
        return np.array([], dtype=float), 0

    values = np.concatenate(arrays).astype("float64", copy=False)
    return np.quantile(values, quantiles), values.size


def quantile_column_name(quantile: float) -> str:
    """Convert 0.9 to a stable p90-style column name."""

    return f"p{int(round(quantile * 100)):02d}"


@dataclass
class GroupMetricAccumulator:
    """Streaming efficiency counters and duration samples for one group."""

    total_requests: int = 0
    completed_requests: int = 0
    pending_requests: int = 0
    duration_sum: float = 0.0
    duration_sum_squares: float = 0.0
    duration_min: float | None = None
    duration_max: float | None = None
    duration_chunks: list[np.ndarray] = field(default_factory=list)
    eligible_counts: Counter = field(default_factory=Counter)
    closed_within_counts: Counter = field(default_factory=Counter)

    def observe(
        self,
        group: pd.DataFrame,
        close_windows_days: tuple[int, ...],
    ) -> None:

        self.total_requests += len(group)
        self.completed_requests += int(group["_completed"].sum())
        self.pending_requests += int(group["_pending"].sum())

        completed_mask = group["_completed"].to_numpy(dtype=bool)

        if completed_mask.any():
            durations = (
                group.loc[completed_mask, "resolution_hours"]
                .to_numpy(dtype="float32", copy=True)
            )

            self.duration_chunks.append(durations)
            self.duration_sum += float(durations.sum(dtype="float64"))
            self.duration_sum_squares += float(
                np.square(durations, dtype="float64").sum()
            )

            batch_min = float(durations.min())
            batch_max = float(durations.max())

            self.duration_min = (
                batch_min
                if self.duration_min is None
                else min(self.duration_min, batch_min)
            )
            self.duration_max = (
                batch_max
                if self.duration_max is None
                else max(self.duration_max, batch_max)
            )

        for days in close_windows_days:
            self.eligible_counts[days] += int(
                group[f"_eligible_{days}d"].sum()
            )
            self.closed_within_counts[days] += int(
                group[f"_closed_within_{days}d"].sum()
            )

    def finalize(
        self,
        dimensions: dict[str, Any],
        config: EfficiencyConfig,
    ) -> dict[str, Any]:

        quantiles, duration_count = quantile_array(
            self.duration_chunks,
            config.quantiles,
        )

        mean_duration = (
            self.duration_sum / duration_count
            if duration_count
            else None
        )

        variance = None

        if duration_count:
            variance = max(
                0.0,
                self.duration_sum_squares / duration_count
                - mean_duration**2,
            )

        row = {
            **dimensions,
            "total_requests": self.total_requests,
            "completed_requests": self.completed_requests,
            "pending_candidates": self.pending_requests,
            "completion_rate_pct": safe_percentage(
                self.completed_requests,
                self.total_requests,
            ),
            "pending_rate_pct": safe_percentage(
                self.pending_requests,
                self.total_requests,
            ),
            "duration_sample_count": duration_count,
            "duration_mean_hours": mean_duration,
            "duration_std_hours": (
                math.sqrt(variance)
                if variance is not None
                else None
            ),
            "duration_min_hours": self.duration_min,
            "duration_max_hours": self.duration_max,
        }

        for quantile, value in zip(config.quantiles, quantiles):
            row[quantile_column_name(quantile) + "_hours"] = float(value)

        for days in config.close_windows_days:
            eligible = self.eligible_counts[days]
            closed = self.closed_within_counts[days]

            row[f"eligible_{days}d_requests"] = eligible
            row[f"closed_within_{days}d_requests"] = closed
            row[f"closed_within_{days}d_rate_pct"] = safe_percentage(
                closed,
                eligible,
            )

        row["sample_sufficient"] = (
            duration_count >= config.min_group_size
        )

        return row


@dataclass
class BacklogAccumulator:
    """Streaming pending-count and age statistics for one group."""

    total_requests: int = 0
    pending_requests: int = 0
    age_chunks: list[np.ndarray] = field(default_factory=list)
    inactivity_chunks: list[np.ndarray] = field(default_factory=list)
    bucket_counts: Counter = field(default_factory=Counter)
    missing_update_count: int = 0
    invalid_update_count: int = 0

    def observe(self, group: pd.DataFrame) -> None:

        self.total_requests += len(group)

        pending_mask = group["_pending"].to_numpy(dtype=bool)
        pending_group = group.loc[pending_mask]

        self.pending_requests += len(pending_group)

        if pending_group.empty:
            return

        ages = pending_group["_age_hours"].dropna().to_numpy(
            dtype="float32",
            copy=True,
        )

        if ages.size:
            self.age_chunks.append(ages)

        inactivity = pending_group["_inactivity_hours"].dropna().to_numpy(
            dtype="float32",
            copy=True,
        )

        if inactivity.size:
            self.inactivity_chunks.append(inactivity)

        bucket_values = (
            pending_group["_backlog_bucket"]
            .dropna()
            .astype("string")
            .value_counts()
        )

        for label, count in bucket_values.items():
            self.bucket_counts[str(label)] += int(count)

        self.missing_update_count += int(
            pending_group["_updated"].isna().sum()
        )

        update_exists = pending_group["_updated"].notna()
        update_before_created = (
            update_exists
            & (
                pending_group["_updated"]
                < pending_group["_created"]
            )
        )

        self.invalid_update_count += int(
            update_before_created.sum()
        )

    def finalize(
        self,
        dimensions: dict[str, Any],
        config: EfficiencyConfig,
    ) -> dict[str, Any]:

        age_quantiles, age_count = quantile_array(
            self.age_chunks,
            config.quantiles,
        )

        inactivity_quantiles, inactivity_count = quantile_array(
            self.inactivity_chunks,
            config.quantiles,
        )

        row = {
            **dimensions,
            "total_requests": self.total_requests,
            "pending_candidates": self.pending_requests,
            "pending_rate_pct": safe_percentage(
                self.pending_requests,
                self.total_requests,
            ),
            "backlog_age_sample_count": age_count,
            "missing_update_date_count": self.missing_update_count,
            "invalid_update_date_count": self.invalid_update_count,
        }

        for quantile, value in zip(config.quantiles, age_quantiles):
            row[
                "pending_age_" + quantile_column_name(quantile) + "_hours"
            ] = float(value)

        for quantile, value in zip(
            config.quantiles,
            inactivity_quantiles,
        ):
            row[
                "inactivity_" + quantile_column_name(quantile) + "_hours"
            ] = float(value)

        for label in BACKLOG_BIN_LABELS:
            count = self.bucket_counts.get(label, 0)
            row[f"age_bucket_{label}"] = count
            row[f"age_bucket_{label}_pct"] = safe_percentage(
                count,
                self.pending_requests,
            )

        return row


class EfficiencyEngine:
    """Accumulate all four efficiency tasks in one scan of Direction 4."""

    def __init__(self, config: EfficiencyConfig):
        config.validate()

        self.config = config
        self.snapshot_cutoff = (
            pd.Timestamp(config.snapshot_date.isoformat())
            + timedelta(days=1)
        )

        self.rows_processed = 0
        self.batch_count = 0
        self.data_quality: Counter = Counter()
        self.status_counts: Counter = Counter()
        self.duration_bin_counts: Counter = Counter()

        self.overall_metrics = GroupMetricAccumulator()
        self.overall_backlog = BacklogAccumulator()

        self.group_metrics: dict[
            str,
            dict[tuple[str, ...], GroupMetricAccumulator],
        ] = {
            spec.name: defaultdict(GroupMetricAccumulator)
            for spec in EFFICIENCY_GROUPS
        }

        self.group_backlog: dict[
            str,
            dict[tuple[str, ...], BacklogAccumulator],
        ] = {
            spec.name: defaultdict(BacklogAccumulator)
            for spec in BACKLOG_GROUPS
        }

        self.group_dimensions: dict[
            str,
            dict[tuple[str, ...], dict[str, Any]],
        ] = {
            spec.name: {}
            for spec in (
                EFFICIENCY_GROUPS + BACKLOG_GROUPS
            )
        }

    def process_batch(self, raw_df: pd.DataFrame) -> None:
        """Process one pandas batch produced by PyArrow."""

        missing_columns = [
            column
            for column in REQUIRED_COLUMNS
            if column not in raw_df.columns
        ]

        if missing_columns:
            raise ValueError(
                "Direction 4 数据缺少必要字段："
                + ", ".join(missing_columns)
            )

        if raw_df.empty:
            return

        self.batch_count += 1
        self.rows_processed += len(raw_df)
        self.data_quality["rows_read"] += len(raw_df)

        df = raw_df[list(REQUIRED_COLUMNS)].copy()

        for column in GROUP_COLUMNS:
            df[column] = (
                df[column]
                .astype("string")
                .str.strip()
                .replace("", pd.NA)
            )

        df["_created"] = pd.to_datetime(
            df["created_date"],
            errors="coerce",
        )
        df["_closed"] = pd.to_datetime(
            df["closed_date"],
            errors="coerce",
        )
        df["_updated"] = pd.to_datetime(
            df["resolution_action_updated_date"],
            errors="coerce",
        )

        df["_status_clean"] = (
            df["status"]
            .astype("string")
            .str.strip()
            .str.upper()
            .replace("", pd.NA)
        )

        derived_month = df["_created"].dt.strftime("%Y-%m")
        df["_created_month"] = (
            df["year_month"]
            .astype("string")
            .str.strip()
            .replace("", pd.NA)
            .fillna(derived_month)
        )
        # Backlog grouping uses the public "created_month" name while the
        # internal working column carries the underscore prefix.
        df["created_month"] = df["_created_month"]

        df["resolution_hours"] = pd.to_numeric(
            df["resolution_hours"],
            errors="coerce",
        )

        df["_has_closed"] = df["_closed"].notna()
        df["_completed"] = (
            df["_created"].notna()
            & df["_closed"].notna()
            & (df["_closed"] >= df["_created"])
            & df["resolution_hours"].notna()
            & (df["resolution_hours"] >= 0)
        )
        df["_pending"] = (
            df["_created"].notna()
            & df["_closed"].isna()
        )

        df["_observed_hours"] = (
            self.snapshot_cutoff - df["_created"]
        ).dt.total_seconds() / 3600

        for days in self.config.close_windows_days:
            eligible = (
                df["_observed_hours"] >= days * 24
            )
            df[f"_eligible_{days}d"] = eligible
            df[f"_closed_within_{days}d"] = (
                eligible
                &
                df["_completed"]
                & (
                    df["resolution_hours"]
                    <= days * 24
                )
            )

        completed_duration = df.loc[
            df["_completed"],
            "resolution_hours",
        ]

        duration_bucket = pd.cut(
            completed_duration,
            bins=DURATION_BIN_EDGES_HOURS,
            labels=DURATION_BIN_LABELS,
            right=False,
            include_lowest=True,
        )

        for label, count in duration_bucket.value_counts().items():
            self.duration_bin_counts[str(label)] += int(count)

        df["_age_hours"] = (
            self.snapshot_cutoff - df["_created"]
        ).dt.total_seconds() / 3600
        df.loc[
            ~df["_pending"] | (df["_age_hours"] < 0),
            "_age_hours",
        ] = np.nan

        df["_backlog_bucket"] = pd.cut(
            df["_age_hours"] / 24.0,
            bins=BACKLOG_BIN_EDGES_DAYS,
            labels=BACKLOG_BIN_LABELS,
            right=True,
            include_lowest=True,
        ).astype("string")

        update_exists = df["_updated"].notna()
        update_after_created = (
            update_exists
            & df["_created"].notna()
            & (df["_updated"] >= df["_created"])
        )

        inactivity_hours = (
            self.snapshot_cutoff - df["_updated"]
        ).dt.total_seconds() / 3600

        df["_inactivity_hours"] = inactivity_hours.where(
            df["_pending"]
            & update_after_created
            & (inactivity_hours >= 0)
        )

        self._update_data_quality(raw_df, df)
        self._update_overall(df)

        for spec in EFFICIENCY_GROUPS:
            self._update_group_metrics(df, spec)

        for spec in BACKLOG_GROUPS:
            self._update_group_backlog(df, spec)

    def _update_data_quality(
        self,
        raw_df: pd.DataFrame,
        df: pd.DataFrame,
    ) -> None:

        unique_keys = raw_df["unique_key"]
        self.data_quality["missing_unique_key"] += int(
            is_non_missing(unique_keys).eq(False).sum()
        )
        self.data_quality["duplicate_unique_key_within_batch"] += int(
            unique_keys.duplicated(keep=False).sum()
        )

        created_raw = raw_df["created_date"]
        closed_raw = raw_df["closed_date"]
        updated_raw = raw_df["resolution_action_updated_date"]

        self.data_quality["missing_created_date"] += int(
            created_raw.isna().sum()
        )
        self.data_quality["invalid_created_date"] += int(
            (
                created_raw.notna()
                & df["_created"].isna()
            ).sum()
        )
        self.data_quality["missing_closed_date"] += int(
            closed_raw.isna().sum()
        )
        self.data_quality["invalid_closed_date"] += int(
            (
                closed_raw.notna()
                & df["_closed"].isna()
            ).sum()
        )
        self.data_quality["missing_update_date"] += int(
            updated_raw.isna().sum()
        )
        self.data_quality["invalid_update_date"] += int(
            (
                updated_raw.notna()
                & df["_updated"].isna()
            ).sum()
        )

        closed_before_created = (
            df["_created"].notna()
            & df["_closed"].notna()
            & (df["_closed"] < df["_created"])
        )
        update_before_created = (
            df["_created"].notna()
            & df["_updated"].notna()
            & (df["_updated"] < df["_created"])
        )
        future_created = (
            df["_created"].notna()
            & (df["_created"] > self.snapshot_cutoff)
        )

        self.data_quality["closed_before_created"] += int(
            closed_before_created.sum()
        )
        self.data_quality["update_before_created"] += int(
            update_before_created.sum()
        )
        self.data_quality["created_after_snapshot_cutoff"] += int(
            future_created.sum()
        )
        self.data_quality["closed_date_without_duration"] += int(
            (
                df["_closed"].notna()
                & df["resolution_hours"].isna()
            ).sum()
        )
        self.data_quality["negative_duration"] += int(
            (df["resolution_hours"] < 0).sum()
        )
        self.data_quality["duration_without_closed_date"] += int(
            (
                df["_closed"].isna()
                & df["resolution_hours"].notna()
            ).sum()
        )
        self.data_quality["completed_requests"] += int(
            df["_completed"].sum()
        )
        self.data_quality["pending_candidates"] += int(
            df["_pending"].sum()
        )

        status_closed = df["_status_clean"].eq("CLOSED")
        status_present = df["_status_clean"].notna()
        non_closed_status = status_present & ~status_closed

        self.data_quality[
            "closed_status_without_closed_date"
        ] += int(
            (status_closed & df["_closed"].isna()).sum()
        )
        self.data_quality[
            "non_closed_status_with_closed_date"
        ] += int(
            (non_closed_status & df["_closed"].notna()).sum()
        )
        self.data_quality[
            "missing_status_with_closed_date"
        ] += int(
            (~status_present & df["_closed"].notna()).sum()
        )

        for field in GROUP_COLUMNS:
            self.data_quality[
                f"missing_{field}"
            ] += int((~is_non_missing(df[field])).sum())

        for spec in EFFICIENCY_GROUPS + BACKLOG_GROUPS:
            group_available = pd.Series(True, index=df.index)

            for column in spec.columns:
                group_available &= is_non_missing(df[column])

            self.data_quality[
                f"missing_group_key__{spec.name}"
            ] += int((~group_available).sum())

        status_values = (
            df["_status_clean"]
            .fillna("(Missing)")
            .value_counts()
        )

        for status, count in status_values.items():
            self.status_counts[str(status)] += int(count)

    def _update_overall(self, df: pd.DataFrame) -> None:

        self.overall_metrics.observe(
            df,
            self.config.close_windows_days,
        )
        self.overall_backlog.observe(df)

    def _update_group_metrics(
        self,
        df: pd.DataFrame,
        spec: GroupSpec,
    ) -> None:

        columns = list(spec.columns)
        available = pd.Series(True, index=df.index)

        for column in columns:
            available &= is_non_missing(df[column])

        working = df.loc[
            available,
            columns
            + [
                "resolution_hours",
                "_completed",
                "_pending",
                *[
                    f"_eligible_{days}d"
                    for days in self.config.close_windows_days
                ],
                *[
                    f"_closed_within_{days}d"
                    for days in self.config.close_windows_days
                ],
            ],
        ]

        for key, group in working.groupby(
            columns,
            sort=False,
            dropna=False,
        ):
            key_tuple = key if isinstance(key, tuple) else (key,)
            key_tuple = tuple(str(value) for value in key_tuple)

            if key_tuple not in self.group_dimensions[spec.name]:
                self.group_dimensions[spec.name][key_tuple] = {
                    column: value
                    for column, value in zip(
                        spec.columns,
                        key_tuple,
                    )
                }

            self.group_metrics[spec.name][key_tuple].observe(
                group,
                self.config.close_windows_days,
            )

    def _update_group_backlog(
        self,
        df: pd.DataFrame,
        spec: GroupSpec,
    ) -> None:

        columns = list(spec.columns)
        available = pd.Series(True, index=df.index)

        for column in columns:
            available &= is_non_missing(df[column])

        working = df.loc[
            available,
            columns
            + [
                "_created",
                "_updated",
                "_pending",
                "_age_hours",
                "_inactivity_hours",
                "_backlog_bucket",
            ],
        ]

        for key, group in working.groupby(
            columns,
            sort=False,
            dropna=False,
        ):
            key_tuple = key if isinstance(key, tuple) else (key,)
            key_tuple = tuple(str(value) for value in key_tuple)

            if key_tuple not in self.group_dimensions[spec.name]:
                self.group_dimensions[spec.name][key_tuple] = {
                    column: value
                    for column, value in zip(
                        spec.columns,
                        key_tuple,
                    )
                }

            self.group_backlog[spec.name][key_tuple].observe(group)

    def build_results(self) -> dict[str, Any]:
        """Finalize all aggregates and return logical result tables."""

        overall = self.overall_metrics.finalize(
            {"group": "overall"},
            self.config,
        )

        duration_bins = []
        duration_total = sum(self.duration_bin_counts.values())

        for label in DURATION_BIN_LABELS:
            count = self.duration_bin_counts.get(label, 0)
            duration_bins.append(
                {
                    "duration_bin": label,
                    "completed_requests": count,
                    "share_of_completed_pct": safe_percentage(
                        count,
                        duration_total,
                    ),
                }
            )

        efficiency_groups = {}

        for spec in EFFICIENCY_GROUPS:
            rows = []

            for key_tuple, accumulator in (
                self.group_metrics[spec.name].items()
            ):
                dimensions = self.group_dimensions[spec.name][key_tuple]
                rows.append(
                    accumulator.finalize(
                        dimensions,
                        self.config,
                    )
                )

            efficiency_groups[spec.name] = pd.DataFrame(rows)

        backlog_groups = {}

        for spec in BACKLOG_GROUPS:
            rows = []

            for key_tuple, accumulator in (
                self.group_backlog[spec.name].items()
            ):
                dimensions = self.group_dimensions[spec.name][key_tuple]
                rows.append(
                    accumulator.finalize(
                        dimensions,
                        self.config,
                    )
                )

            backlog_groups[spec.name] = pd.DataFrame(rows)

        overall_backlog = self.overall_backlog.finalize(
            {"group": "overall"},
            self.config,
        )

        return {
            "overall": overall,
            "duration_bins": pd.DataFrame(duration_bins),
            "overall_backlog": overall_backlog,
            "efficiency_groups": efficiency_groups,
            "backlog_groups": backlog_groups,
            "data_quality": {
                **dict(self.data_quality),
                "rows_processed": self.rows_processed,
                "batch_count": self.batch_count,
                "snapshot_date": self.config.snapshot_date.isoformat(),
                "snapshot_cutoff_exclusive": (
                    self.snapshot_cutoff.isoformat()
                ),
                "status_counts": dict(
                    sorted(self.status_counts.items())
                ),
                "note": (
                    "Global unique_key deduplication is performed upstream. "
                    "This analysis reports duplicate keys found within a batch "
                    "and does not repeat the expensive global dedup pass."
                ),
            },
        }


def resolve_direction4_path(path: Path) -> Path:
    """Accept either Direction 4 itself or a parent output directory."""

    if (path / "direction_4_resolution").is_dir():
        return path / "direction_4_resolution"

    return path


def validate_results(
    results: dict[str, Any],
    config: EfficiencyConfig,
) -> None:
    """Fail fast if aggregate counts or rate denominators do not reconcile."""

    overall = results["overall"]
    backlog = results["overall_backlog"]
    quality = results["data_quality"]

    if overall["total_requests"] != quality["rows_processed"]:
        raise RuntimeError("Overall request count does not match scan count")

    if (
        overall["completed_requests"] + overall["pending_candidates"]
        > overall["total_requests"]
    ):
        raise RuntimeError("Completed and pending counts overlap")

    duration_bin_total = int(
        results["duration_bins"]["completed_requests"].sum()
    )

    if duration_bin_total != overall["completed_requests"]:
        raise RuntimeError(
            "Duration bins do not sum to completed requests"
        )

    if backlog["pending_candidates"] != overall["pending_candidates"]:
        raise RuntimeError(
            "Overall backlog and efficiency pending counts differ"
        )

    age_bucket_total = sum(
        backlog.get(f"age_bucket_{label}", 0)
        for label in BACKLOG_BIN_LABELS
    )

    if age_bucket_total > backlog["pending_candidates"]:
        raise RuntimeError(
            "Backlog age buckets exceed pending candidates"
        )

    for days in config.close_windows_days:
        if (
            overall[f"closed_within_{days}d_requests"]
            > overall[f"eligible_{days}d_requests"]
        ):
            raise RuntimeError(
                f"{days}-day numerator exceeds denominator"
            )

    grouped_results = {
        **results["efficiency_groups"],
        **results["backlog_groups"],
    }

    for name, dataframe in grouped_results.items():
        accounted = int(dataframe["total_requests"].sum()) + int(
            quality.get(f"missing_group_key__{name}", 0)
        )

        if accounted != overall["total_requests"]:
            raise RuntimeError(
                f"{name} totals do not reconcile with overall data"
            )

    for dataframe in results["efficiency_groups"].values():
        if dataframe.empty:
            continue

        if (dataframe["completed_requests"] > dataframe["total_requests"]).any():
            raise RuntimeError("A group contains more completed than total rows")

        if (dataframe["pending_candidates"] > dataframe["total_requests"]).any():
            raise RuntimeError("A group contains more pending than total rows")


def scan_direction4(
    config: EfficiencyConfig,
) -> tuple[dict[str, Any], int]:
    """Scan Direction 4 Parquet data and return all analysis results."""

    input_path = resolve_direction4_path(config.input_dir)

    if not input_path.exists():
        raise FileNotFoundError(
            f"Direction 4 input does not exist: {input_path}"
        )

    dataset = ds.dataset(
        str(input_path),
        format="parquet",
    )

    schema_names = set(dataset.schema.names)
    missing_columns = [
        column
        for column in REQUIRED_COLUMNS
        if column not in schema_names
    ]

    if missing_columns:
        raise ValueError(
            "Direction 4 schema is missing fields: "
            + ", ".join(missing_columns)
        )

    expected_rows = dataset.count_rows()
    engine = EfficiencyEngine(config)
    scanner = dataset.scanner(
        columns=list(REQUIRED_COLUMNS),
        batch_size=config.batch_size,
    )

    for batch in scanner.to_batches():
        engine.process_batch(batch.to_pandas())

    if engine.rows_processed != expected_rows:
        raise RuntimeError(
            "Processed row count does not match Parquet row count: "
            f"{engine.rows_processed:,} != {expected_rows:,}"
        )

    results = engine.build_results()
    validate_results(results, config)

    return results, expected_rows
