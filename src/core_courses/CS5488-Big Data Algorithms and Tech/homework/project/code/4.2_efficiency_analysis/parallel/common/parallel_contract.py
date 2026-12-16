"""Shared metric contract for Spark and Hadoop efficiency jobs.

This module intentionally uses only the Python standard library so that it can
be shipped to Hadoop Streaming tasks and imported by PySpark workers.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any, Iterable


REQUIRED_INPUT_COLUMNS = (
    "unique_key",
    "complaint_type",
    "descriptor",
    "agency",
    "agency_name",
    "status",
    "created_date",
    "closed_date",
    "resolution_action_updated_date",
    "borough_clean",
    "year_month",
    "resolution_hours",
)

CLOSE_WINDOWS_DAYS = (1, 7, 30)
MIN_GROUP_SIZE = 100

# Fine-grained bins make histogram-based P50/P90 more stable while remaining
# mergeable across map partitions.
DURATION_BIN_EDGES_HOURS = (
    0.0,
    0.25,
    0.5,
    1.0,
    2.0,
    4.0,
    8.0,
    12.0,
    24.0,
    48.0,
    72.0,
    168.0,
    336.0,
    720.0,
    1_440.0,
    2_160.0,
    4_320.0,
    8_760.0,
    float("inf"),
)

BACKLOG_BIN_EDGES_DAYS = (
    0.0,
    7.0,
    30.0,
    90.0,
    365.0,
    float("inf"),
)


def _edge_label(edge: float, unit: str) -> str:

    if math.isinf(edge):
        return "inf"

    if edge == int(edge):
        value = str(int(edge))
    else:
        value = f"{edge:g}"

    return f"{value}{unit}"


def make_bin_labels(
    edges: tuple[float, ...],
    unit: str,
) -> tuple[str, ...]:

    labels = []

    for lower, upper in zip(edges, edges[1:]):
        labels.append(
            f"{_edge_label(lower, unit)}-"
            f"{_edge_label(upper, unit)}"
        )

    return tuple(labels)


DURATION_BIN_LABELS = make_bin_labels(
    DURATION_BIN_EDGES_HOURS,
    "h",
)

BACKLOG_BIN_LABELS = make_bin_labels(
    BACKLOG_BIN_EDGES_DAYS,
    "d",
)


@dataclass(frozen=True)
class AnalysisView:
    """One grouping view emitted by a record."""

    analysis_type: str
    mode: str
    columns: tuple[str, ...]


GROUP_VIEWS = (
    AnalysisView("overall", "both", ()),
    AnalysisView(
        "complaint_type",
        "efficiency",
        ("complaint_type",),
    ),
    AnalysisView(
        "complaint_descriptor",
        "efficiency",
        ("complaint_type", "descriptor"),
    ),
    AnalysisView(
        "borough",
        "efficiency",
        ("borough_clean",),
    ),
    AnalysisView(
        "agency",
        "efficiency",
        ("agency", "agency_name"),
    ),
    AnalysisView(
        "agency_complaint",
        "efficiency",
        ("agency", "agency_name", "complaint_type"),
    ),
    AnalysisView(
        "backlog_complaint",
        "backlog",
        ("complaint_type",),
    ),
    AnalysisView(
        "backlog_borough",
        "backlog",
        ("borough_clean",),
    ),
    AnalysisView(
        "backlog_agency",
        "backlog",
        ("agency", "agency_name"),
    ),
    AnalysisView(
        "backlog_month",
        "backlog",
        ("year_month",),
    ),
)


STAT_KEYS = (
    "total_requests",
    "completed_requests",
    "pending_candidates",
    "duration_sum_hours",
    "duration_square_sum",
    "duration_min_hours",
    "duration_max_hours",
    "pending_age_sum_hours",
    "pending_age_min_hours",
    "pending_age_max_hours",
    "inactivity_sum_hours",
    "eligible_1d",
    "closed_within_1d",
    "eligible_7d",
    "closed_within_7d",
    "eligible_30d",
    "closed_within_30d",
    "closed_status_without_closed_date",
    "non_closed_status_with_closed_date",
    "missing_status_with_closed_date",
    "closed_before_created",
    "negative_duration",
    "closed_date_without_duration",
    "duration_without_closed_date",
    "created_after_snapshot_cutoff",
    "missing_update_date",
    "invalid_update_date",
)


def blank(value: Any) -> bool:

    return value is None or (
        isinstance(value, str) and not value.strip()
    )


def clean_text(value: Any) -> str:

    if blank(value):
        return ""

    return str(value).strip()


def parse_datetime(value: Any) -> datetime | None:

    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        normalized = value.strip().replace("Z", "+00:00")

        try:
            parsed = datetime.fromisoformat(normalized)
        except ValueError:
            return None
    else:
        return None

    if parsed.tzinfo is not None:
        parsed = parsed.replace(tzinfo=None)

    return parsed


def parse_float(value: Any) -> float | None:

    if value is None or isinstance(value, bool):
        return None

    try:
        number = float(value)
    except (TypeError, ValueError):
        return None

    if not math.isfinite(number):
        return None

    return number


def snapshot_cutoff(snapshot_date: date) -> datetime:

    return datetime.combine(
        snapshot_date + timedelta(days=1),
        time.min,
    )


def find_bin(
    value: float | None,
    edges: tuple[float, ...],
    labels: tuple[str, ...],
) -> str | None:

    if value is None or value < 0:
        return None

    for index, (lower, upper) in enumerate(
        zip(edges, edges[1:])
    ):
        if lower <= value < upper:
            return labels[index]

    return labels[-1]


def duration_bin(value: float | None) -> str | None:

    return find_bin(
        value,
        DURATION_BIN_EDGES_HOURS,
        DURATION_BIN_LABELS,
    )


def backlog_bin(age_days: float | None) -> str | None:

    return find_bin(
        age_days,
        BACKLOG_BIN_EDGES_DAYS,
        BACKLOG_BIN_LABELS,
    )


def build_record_features(
    record: dict[str, Any],
    snapshot_date: date,
) -> dict[str, Any]:
    """Derive all record-level values needed by both engines."""

    cutoff = snapshot_cutoff(snapshot_date)

    created = parse_datetime(record.get("created_date"))
    closed = parse_datetime(record.get("closed_date"))
    updated = parse_datetime(
        record.get("resolution_action_updated_date")
    )

    duration = parse_float(record.get("resolution_hours"))
    status = clean_text(record.get("status")).upper()

    completed = (
        created is not None
        and closed is not None
        and closed >= created
        and duration is not None
        and duration >= 0
    )

    pending = created is not None and closed is None
    observed_hours = (
        (cutoff - created).total_seconds() / 3600
        if created is not None
        else None
    )

    eligible = {}
    closed_within = {}

    for days in CLOSE_WINDOWS_DAYS:
        is_eligible = (
            observed_hours is not None
            and observed_hours >= days * 24
        )
        eligible[days] = is_eligible
        closed_within[days] = (
            is_eligible
            and completed
            and duration is not None
            and duration <= days * 24
        )

    pending_age_hours = None
    inactivity_hours = None
    age_bucket = None

    if pending:
        raw_age = (cutoff - created).total_seconds() / 3600

        if raw_age >= 0:
            pending_age_hours = raw_age
            age_bucket = backlog_bin(raw_age / 24.0)

        if (
            updated is not None
            and updated >= created
            and cutoff >= updated
        ):
            inactivity_hours = (
                (cutoff - updated).total_seconds() / 3600
            )

    status_closed = status == "CLOSED"
    status_present = bool(status)
    non_closed_status = status_present and not status_closed

    features = {
        "created": created,
        "closed": closed,
        "updated": updated,
        "duration": duration,
        "completed": completed,
        "pending": pending,
        "observed_hours": observed_hours,
        "eligible": eligible,
        "closed_within": closed_within,
        "duration_bin": (
            duration_bin(duration) if completed else None
        ),
        "pending_age_hours": pending_age_hours,
        "backlog_bin": age_bucket,
        "inactivity_hours": inactivity_hours,
        "closed_status_without_closed_date": (
            status_closed and closed is None
        ),
        "non_closed_status_with_closed_date": (
            non_closed_status and closed is not None
        ),
        "missing_status_with_closed_date": (
            not status_present and closed is not None
        ),
        "closed_before_created": (
            created is not None
            and closed is not None
            and closed < created
        ),
        "negative_duration": (
            duration is not None and duration < 0
        ),
        "closed_date_without_duration": (
            closed is not None and duration is None
        ),
        "duration_without_closed_date": (
            closed is None and duration is not None
        ),
        "created_after_snapshot_cutoff": (
            created is not None and created > cutoff
        ),
        "missing_update_date": updated is None,
        "invalid_update_date": (
            created is not None
            and updated is not None
            and updated < created
        ),
    }

    return features


def build_view_records(
    record: dict[str, Any],
    features: dict[str, Any],
) -> Iterable[dict[str, Any]]:
    """Emit one logical partial record for each valid grouping view."""

    for view in GROUP_VIEWS:
        dimensions = []
        valid = True

        for column in view.columns:
            value = clean_text(record.get(column))

            if not value:
                valid = False
                break

            dimensions.append(value)

        if not valid:
            continue

        dimensions.extend([""] * (3 - len(dimensions)))

        yield {
            "analysis_type": view.analysis_type,
            "dimension_1": dimensions[0],
            "dimension_2": dimensions[1],
            "dimension_3": dimensions[2],
        }


def build_partial_stats(features: dict[str, Any]) -> dict[str, Any]:
    """Build an additive statistics payload for one emitted record."""

    duration = features["duration"]
    completed = bool(features["completed"])
    pending = bool(features["pending"])
    pending_age = features["pending_age_hours"]
    inactivity = features["inactivity_hours"]

    stats = {
        "total_requests": 1,
        "completed_requests": int(completed),
        "pending_candidates": int(pending),
        "duration_sum_hours": (
            float(duration) if completed else 0.0
        ),
        "duration_square_sum": (
            float(duration) ** 2 if completed else 0.0
        ),
        "duration_min_hours": (
            float(duration) if completed else None
        ),
        "duration_max_hours": (
            float(duration) if completed else None
        ),
        "pending_age_sum_hours": (
            float(pending_age) if pending_age is not None else 0.0
        ),
        "pending_age_min_hours": (
            float(pending_age) if pending_age is not None else None
        ),
        "pending_age_max_hours": (
            float(pending_age) if pending_age is not None else None
        ),
        "inactivity_sum_hours": (
            float(inactivity) if inactivity is not None else 0.0
        ),
        "duration_bins": {},
        "backlog_bins": {},
    }

    for days in CLOSE_WINDOWS_DAYS:
        stats[f"eligible_{days}d"] = int(
            features["eligible"][days]
        )
        stats[f"closed_within_{days}d"] = int(
            features["closed_within"][days]
        )

    for key in (
        "closed_status_without_closed_date",
        "non_closed_status_with_closed_date",
        "missing_status_with_closed_date",
        "closed_before_created",
        "negative_duration",
        "closed_date_without_duration",
        "duration_without_closed_date",
        "created_after_snapshot_cutoff",
        "missing_update_date",
        "invalid_update_date",
    ):
        stats[key] = int(bool(features[key]))

    if features["duration_bin"]:
        stats["duration_bins"][features["duration_bin"]] = 1

    if features["backlog_bin"]:
        stats["backlog_bins"][features["backlog_bin"]] = 1

    return stats


def merge_partial_stats(
    left: dict[str, Any],
    right: dict[str, Any],
) -> dict[str, Any]:
    """Merge two additive payloads; safe for Mapper, Combiner, and Reducer."""

    result = {}

    for key in STAT_KEYS:
        left_value = left.get(key, 0)
        right_value = right.get(key, 0)

        if key.endswith("_min_hours"):
            values = [
                value
                for value in (left_value, right_value)
                if value is not None
            ]
            result[key] = min(values) if values else None
        elif key.endswith("_max_hours"):
            values = [
                value
                for value in (left_value, right_value)
                if value is not None
            ]
            result[key] = max(values) if values else None
        else:
            result[key] = left_value + right_value

    for bins_key in ("duration_bins", "backlog_bins"):
        merged = dict(left.get(bins_key, {}))

        for label, count in right.get(bins_key, {}).items():
            merged[label] = merged.get(label, 0) + count

        result[bins_key] = merged

    return result


def empty_partial_stats() -> dict[str, Any]:

    result = {key: 0 for key in STAT_KEYS}

    for key in STAT_KEYS:
        if key.endswith("_min_hours") or key.endswith("_max_hours"):
            result[key] = None

    result["duration_bins"] = {}
    result["backlog_bins"] = {}

    return result


def safe_percentage(
    numerator: int | float,
    denominator: int | float,
) -> float | None:

    if denominator == 0:
        return None

    return numerator / denominator * 100.0


def estimate_quantiles_from_histogram(
    counts: dict[str, int],
    labels: tuple[str, ...],
    edges: tuple[float, ...],
    quantiles: tuple[float, ...],
    maximum: float | None,
) -> dict[str, float | None]:
    """Estimate quantiles by linear interpolation inside fixed histogram bins."""

    total = sum(int(counts.get(label, 0)) for label in labels)

    if total == 0:
        return {
            f"p{int(round(q * 100)):02d}": None
            for q in quantiles
        }

    result = {}

    for quantile in quantiles:
        target = quantile * total
        cumulative = 0
        estimate = None

        for index, label in enumerate(labels):
            count = int(counts.get(label, 0))

            if count == 0:
                continue

            if cumulative + count >= target:
                lower = edges[index]
                upper = edges[index + 1]
                fraction = (target - cumulative) / count

                if math.isinf(upper):
                    estimate = (
                        float(maximum)
                        if maximum is not None
                        else lower
                    )
                else:
                    estimate = lower + fraction * (upper - lower)

                break

            cumulative += count

        result[f"p{int(round(quantile * 100)):02d}"] = estimate

    return result


def build_metric_row(
    analysis_type: str,
    dimensions: tuple[str, str, str],
    stats: dict[str, Any],
    quantiles: tuple[float, ...] = (0.5, 0.75, 0.9, 0.95),
) -> dict[str, Any]:
    """Convert merged statistics into the shared wide output schema."""

    completed = int(stats["completed_requests"])
    pending = int(stats["pending_candidates"])
    total = int(stats["total_requests"])

    duration_quantiles = estimate_quantiles_from_histogram(
        stats["duration_bins"],
        DURATION_BIN_LABELS,
        DURATION_BIN_EDGES_HOURS,
        quantiles,
        stats.get("duration_max_hours"),
    )

    backlog_quantiles = estimate_quantiles_from_histogram(
        stats["backlog_bins"],
        BACKLOG_BIN_LABELS,
        BACKLOG_BIN_EDGES_DAYS,
        quantiles,
        (
            stats.get("pending_age_max_hours") / 24
            if stats.get("pending_age_max_hours") is not None
            else None
        ),
    )

    row = {
        "analysis_type": analysis_type,
        "dimension_1": dimensions[0],
        "dimension_2": dimensions[1],
        "dimension_3": dimensions[2],
        "total_requests": total,
        "completed_requests": completed,
        "pending_candidates": pending,
        "completion_rate_pct": safe_percentage(completed, total),
        "pending_rate_pct": safe_percentage(pending, total),
        "duration_sum_hours": stats["duration_sum_hours"],
        "duration_mean_hours": (
            stats["duration_sum_hours"] / completed
            if completed
            else None
        ),
        "duration_min_hours": stats.get("duration_min_hours"),
        "duration_max_hours": stats.get("duration_max_hours"),
        "pending_age_sum_hours": stats["pending_age_sum_hours"],
        "pending_age_mean_hours": (
            stats["pending_age_sum_hours"] / pending
            if pending
            else None
        ),
        "pending_age_min_hours": stats.get("pending_age_min_hours"),
        "pending_age_max_hours": stats.get("pending_age_max_hours"),
        "inactivity_sum_hours": stats["inactivity_sum_hours"],
    }

    for key, value in duration_quantiles.items():
        row[f"estimated_duration_{key}_hours"] = value

    for key, value in backlog_quantiles.items():
        row[f"estimated_pending_age_{key}_hours"] = (
            value * 24 if value is not None else None
        )

    for days in CLOSE_WINDOWS_DAYS:
        eligible = int(stats[f"eligible_{days}d"])
        closed = int(stats[f"closed_within_{days}d"])

        row[f"eligible_{days}d_requests"] = eligible
        row[f"closed_within_{days}d_requests"] = closed
        row[f"closed_within_{days}d_rate_pct"] = safe_percentage(
            closed,
            eligible,
        )

    for key in (
        "closed_status_without_closed_date",
        "non_closed_status_with_closed_date",
        "missing_status_with_closed_date",
        "closed_before_created",
        "negative_duration",
        "closed_date_without_duration",
        "duration_without_closed_date",
        "created_after_snapshot_cutoff",
        "missing_update_date",
        "invalid_update_date",
    ):
        row[key] = int(stats[key])

    return row


def duration_bin_rows(
    analysis_type: str,
    dimensions: tuple[str, str, str],
    stats: dict[str, Any],
) -> list[dict[str, Any]]:

    completed = int(stats["completed_requests"])
    rows = []

    for label in DURATION_BIN_LABELS:
        count = int(stats["duration_bins"].get(label, 0))
        rows.append(
            {
                "analysis_type": analysis_type,
                "dimension_1": dimensions[0],
                "dimension_2": dimensions[1],
                "dimension_3": dimensions[2],
                "duration_bin": label,
                "completed_requests": count,
                "share_of_completed_pct": safe_percentage(
                    count,
                    completed,
                ),
            }
        )

    return rows


def backlog_bin_rows(
    analysis_type: str,
    dimensions: tuple[str, str, str],
    stats: dict[str, Any],
) -> list[dict[str, Any]]:

    pending = int(stats["pending_candidates"])
    rows = []

    for label in BACKLOG_BIN_LABELS:
        count = int(stats["backlog_bins"].get(label, 0))
        rows.append(
            {
                "analysis_type": analysis_type,
                "dimension_1": dimensions[0],
                "dimension_2": dimensions[1],
                "dimension_3": dimensions[2],
                "backlog_age_bin": label,
                "pending_candidates": count,
                "share_of_pending_pct": safe_percentage(
                    count,
                    pending,
                ),
            }
        )

    return rows
