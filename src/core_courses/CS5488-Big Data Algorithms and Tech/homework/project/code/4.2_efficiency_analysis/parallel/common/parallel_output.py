"""Shared output schema and atomic writers for parallel engines."""

from __future__ import annotations

import csv
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from parallel_contract import MIN_GROUP_SIZE, empty_partial_stats


GROUP_METRIC_COLUMNS = (
    "analysis_type",
    "dimension_1",
    "dimension_2",
    "dimension_3",
    "total_requests",
    "completed_requests",
    "pending_candidates",
    "completion_rate_pct",
    "pending_rate_pct",
    "duration_sum_hours",
    "duration_mean_hours",
    "duration_min_hours",
    "duration_max_hours",
    "pending_age_sum_hours",
    "pending_age_mean_hours",
    "pending_age_min_hours",
    "pending_age_max_hours",
    "inactivity_sum_hours",
    "estimated_duration_p50_hours",
    "estimated_duration_p75_hours",
    "estimated_duration_p90_hours",
    "estimated_duration_p95_hours",
    "estimated_pending_age_p50_hours",
    "estimated_pending_age_p75_hours",
    "estimated_pending_age_p90_hours",
    "estimated_pending_age_p95_hours",
    "eligible_1d_requests",
    "closed_within_1d_requests",
    "closed_within_1d_rate_pct",
    "eligible_7d_requests",
    "closed_within_7d_requests",
    "closed_within_7d_rate_pct",
    "eligible_30d_requests",
    "closed_within_30d_requests",
    "closed_within_30d_rate_pct",
    "sample_sufficient",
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


DURATION_BIN_COLUMNS = (
    "analysis_type",
    "dimension_1",
    "dimension_2",
    "dimension_3",
    "duration_bin",
    "completed_requests",
    "share_of_completed_pct",
)


BACKLOG_BIN_COLUMNS = (
    "analysis_type",
    "dimension_1",
    "dimension_2",
    "dimension_3",
    "backlog_age_bin",
    "pending_candidates",
    "share_of_pending_pct",
)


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


def write_csv_atomic(
    path: Path,
    columns: tuple[str, ...],
    rows: list[dict[str, Any]],
) -> None:

    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(path.name + ".tmp")

    with temp_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=list(columns),
            extrasaction="ignore",
        )
        writer.writeheader()
        writer.writerows(rows)

    temp_path.replace(path)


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


def normalize_metric_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:

    for row in rows:
        row["sample_sufficient"] = (
            int(row.get("completed_requests") or 0)
            >= MIN_GROUP_SIZE
        )

    return sorted(
        rows,
        key=lambda row: (
            row["analysis_type"],
            -int(row.get("total_requests") or 0),
            row["dimension_1"],
            row["dimension_2"],
            row["dimension_3"],
        ),
    )


def build_quality_payload(
    overall_stats: dict[str, Any],
    engine: str,
    snapshot_date: str,
    input_rows: int,
) -> dict[str, Any]:

    payload = empty_partial_stats()

    for key in payload:
        if key in ("duration_bins", "backlog_bins"):
            continue

        payload[key] = overall_stats.get(key, 0)

    payload.update(
        {
            "analysis_engine": engine,
            "snapshot_date": snapshot_date,
            "input_rows": input_rows,
            "completed_definition": (
                "created_date valid AND closed_date present AND "
                "closed_date >= created_date AND resolution_hours >= 0"
            ),
            "pending_definition": (
                "created_date valid AND closed_date missing"
            ),
            "global_unique_key_check": (
                "not repeated; deduplication belongs to upstream preprocessing"
            ),
            "generated_at": datetime.now(
                timezone.utc
            ).astimezone().isoformat(timespec="seconds"),
        }
    )

    return payload


def write_parallel_outputs(
    output_dir: Path,
    metric_rows: list[dict[str, Any]],
    duration_rows: list[dict[str, Any]],
    backlog_rows: list[dict[str, Any]],
    overall_stats: dict[str, Any],
    engine: str,
    snapshot_date: str,
    input_rows: int,
) -> None:

    output_dir.mkdir(parents=True, exist_ok=True)

    normalized_metrics = normalize_metric_rows(metric_rows)

    write_csv_atomic(
        output_dir / "parallel_group_metrics.csv",
        GROUP_METRIC_COLUMNS,
        normalized_metrics,
    )
    write_csv_atomic(
        output_dir / "parallel_duration_bins.csv",
        DURATION_BIN_COLUMNS,
        duration_rows,
    )
    write_csv_atomic(
        output_dir / "parallel_backlog_bins.csv",
        BACKLOG_BIN_COLUMNS,
        backlog_rows,
    )
    write_json_atomic(
        output_dir / "parallel_quality_summary.json",
        build_quality_payload(
            overall_stats=overall_stats,
            engine=engine,
            snapshot_date=snapshot_date,
            input_rows=input_rows,
        ),
    )
