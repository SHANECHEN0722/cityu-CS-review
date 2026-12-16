"""PySpark implementation of NYC 311 processing-efficiency metrics."""

from __future__ import annotations

import argparse
import time
from datetime import date, datetime
from pathlib import Path
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
COMMON_DIR = Path(__file__).resolve().parents[1] / "common"
sys.path.insert(0, str(COMMON_DIR))

from parallel_contract import (  # noqa: E402
    BACKLOG_BIN_EDGES_DAYS,
    BACKLOG_BIN_LABELS,
    CLOSE_WINDOWS_DAYS,
    DURATION_BIN_EDGES_HOURS,
    DURATION_BIN_LABELS,
    GROUP_VIEWS,
    REQUIRED_INPUT_COLUMNS,
    STAT_KEYS,
    backlog_bin_rows,
    build_metric_row,
    duration_bin_rows,
    empty_partial_stats,
    snapshot_cutoff,
)
from parallel_output import write_parallel_outputs  # noqa: E402

from pyspark import StorageLevel  # noqa: E402
from pyspark.sql import Column, SparkSession  # noqa: E402
from pyspark.sql import functions as F  # noqa: E402


KEY_COLUMNS = (
    "analysis_type",
    "dimension_1",
    "dimension_2",
    "dimension_3",
)


def parse_date(value: str) -> date:

    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "snapshot date must use YYYY-MM-DD"
        ) from exc


def parse_arguments() -> argparse.Namespace:

    parser = argparse.ArgumentParser()
    parser.add_argument("--input-dir", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--snapshot-date", required=True, type=parse_date)
    parser.add_argument(
        "--shuffle-partitions",
        type=int,
        default=64,
    )
    parser.add_argument(
        "--no-cache",
        action="store_true",
    )

    return parser.parse_args()


def resolve_direction4_path(path: Path) -> Path:

    if (path / "direction_4_resolution").is_dir():
        return path / "direction_4_resolution"

    return path


def non_blank(column: Column) -> Column:

    text = F.trim(column.cast("string"))
    return column.isNotNull() & (text != "")


def bin_expression(
    column: Column,
    edges: tuple[float, ...],
    labels: tuple[str, ...],
) -> Column:

    expression = F.lit(None).cast("string")

    for index in range(len(labels) - 1, -1, -1):
        upper = edges[index + 1]

        if upper == float("inf"):
            condition = column >= edges[index]
        else:
            condition = column < upper

        expression = F.when(
            condition,
            F.lit(labels[index]),
        ).otherwise(expression)

    return expression


def build_views_expression() -> Column:

    views = [
        F.struct(
            F.lit("overall").alias("analysis_type"),
            F.lit("").alias("dimension_1"),
            F.lit("").alias("dimension_2"),
            F.lit("").alias("dimension_3"),
        )
    ]

    for view in GROUP_VIEWS:
        if not view.columns:
            continue

        available = F.lit(True)

        for column in view.columns:
            available = available & non_blank(F.col(column))

        dimensions = [
            F.when(
                non_blank(F.col(column)),
                F.trim(F.col(column).cast("string")),
            ).otherwise("")
            for column in view.columns
        ]

        dimensions.extend(
            [F.lit("")] * (3 - len(dimensions))
        )

        struct_value = F.struct(
            F.lit(view.analysis_type).alias("analysis_type"),
            dimensions[0].alias("dimension_1"),
            dimensions[1].alias("dimension_2"),
            dimensions[2].alias("dimension_3"),
        )

        views.append(
            F.when(available, struct_value).otherwise(
                F.lit(None)
            )
        )

    return F.array(*views)


def prepare_dataframe(
    dataframe,
    snapshot_date: date,
):

    cutoff = snapshot_cutoff(snapshot_date)
    cutoff_seconds = F.unix_timestamp(
        F.lit(cutoff.isoformat(sep=" "))
    )

    created = F.to_timestamp("created_date").alias("created_ts")
    closed = F.to_timestamp("closed_date").alias("closed_ts")
    updated = F.to_timestamp(
        "resolution_action_updated_date"
    ).alias("updated_ts")
    duration = F.col("resolution_hours").cast("double")
    status = F.upper(F.trim(F.col("status").cast("string")))

    df = dataframe.select(
        "*",
        created,
        closed,
        updated,
        duration.alias("duration_hours"),
        status.alias("status_clean"),
    )

    completed = (
        F.col("created_ts").isNotNull()
        & F.col("closed_ts").isNotNull()
        & (F.col("closed_ts") >= F.col("created_ts"))
        & F.col("duration_hours").isNotNull()
        & (F.col("duration_hours") >= 0)
    )
    pending = (
        F.col("created_ts").isNotNull()
        & F.col("closed_ts").isNull()
    )

    df = df.withColumn("completed", completed)
    df = df.withColumn("pending", pending)
    df = df.withColumn(
        "observed_hours",
        (
            cutoff_seconds
            - F.unix_timestamp(F.col("created_ts"))
        )
        / F.lit(3600.0),
    )

    for days in CLOSE_WINDOWS_DAYS:
        eligible = F.col("observed_hours") >= days * 24
        df = df.withColumn(
            f"eligible_{days}d",
            eligible,
        )
        df = df.withColumn(
            f"closed_within_{days}d",
            eligible
            & F.col("completed")
            & (F.col("duration_hours") <= days * 24),
        )

    duration_bin = F.when(
        F.col("completed"),
        bin_expression(
            F.col("duration_hours"),
            DURATION_BIN_EDGES_HOURS,
            DURATION_BIN_LABELS,
        ),
    )

    pending_age = F.when(
        F.col("pending") & (F.col("observed_hours") >= 0),
        F.col("observed_hours"),
    )

    backlog_bin = F.when(
        pending_age.isNotNull(),
        bin_expression(
            pending_age / F.lit(24.0),
            BACKLOG_BIN_EDGES_DAYS,
            BACKLOG_BIN_LABELS,
        ),
    )

    inactivity = (
        F.col("pending")
        & F.col("updated_ts").isNotNull()
        & (F.col("updated_ts") >= F.col("created_ts"))
        & (cutoff_seconds >= F.unix_timestamp(F.col("updated_ts")))
    )

    df = df.withColumn("duration_bin", duration_bin)
    df = df.withColumn("pending_age_hours", pending_age)
    df = df.withColumn("backlog_bin", backlog_bin)
    df = df.withColumn(
        "inactivity_hours",
        F.when(
            inactivity,
            (
                cutoff_seconds
                - F.unix_timestamp(F.col("updated_ts"))
            )
            / F.lit(3600.0),
        ),
    )

    df = df.withColumn(
        "closed_status_without_closed_date",
        (F.col("status_clean") == "CLOSED")
        & F.col("closed_ts").isNull(),
    )
    df = df.withColumn(
        "non_closed_status_with_closed_date",
        F.col("status_clean").isNotNull()
        & (F.col("status_clean") != "CLOSED")
        & F.col("closed_ts").isNotNull(),
    )
    df = df.withColumn(
        "missing_status_with_closed_date",
        F.col("status_clean").isNull()
        & F.col("closed_ts").isNotNull(),
    )
    df = df.withColumn(
        "closed_before_created",
        F.col("created_ts").isNotNull()
        & F.col("closed_ts").isNotNull()
        & (F.col("closed_ts") < F.col("created_ts")),
    )
    df = df.withColumn(
        "negative_duration",
        F.col("duration_hours").isNotNull()
        & (F.col("duration_hours") < 0),
    )
    df = df.withColumn(
        "closed_date_without_duration",
        F.col("closed_ts").isNotNull()
        & F.col("duration_hours").isNull(),
    )
    df = df.withColumn(
        "duration_without_closed_date",
        F.col("closed_ts").isNull()
        & F.col("duration_hours").isNotNull(),
    )
    df = df.withColumn(
        "created_after_snapshot_cutoff",
        F.col("created_ts").isNotNull()
        & (
            F.unix_timestamp(F.col("created_ts"))
            > cutoff_seconds
        ),
    )
    df = df.withColumn(
        "missing_update_date",
        F.col("updated_ts").isNull(),
    )
    df = df.withColumn(
        "invalid_update_date",
        F.col("created_ts").isNotNull()
        & F.col("updated_ts").isNotNull()
        & (F.col("updated_ts") < F.col("created_ts")),
    )
    df = df.withColumn("_views", build_views_expression())

    return df


def zero_or_value(
    condition: Column,
    value: Column | int | float = 1,
) -> Column:

    return F.when(condition, value).otherwise(0)


def aggregate_stats(view_df):

    aggregations = [
        F.count(F.lit(1)).alias("total_requests"),
        F.sum(
            zero_or_value(F.col("completed"))
        ).alias("completed_requests"),
        F.sum(
            zero_or_value(F.col("pending"))
        ).alias("pending_candidates"),
        F.sum(
            F.when(
                F.col("completed"),
                F.col("duration_hours"),
            ).otherwise(0.0)
        ).alias("duration_sum_hours"),
        F.sum(
            F.when(
                F.col("completed"),
                F.col("duration_hours")
                * F.col("duration_hours"),
            ).otherwise(0.0)
        ).alias("duration_square_sum"),
        F.min(
            F.when(
                F.col("completed"),
                F.col("duration_hours"),
            )
        ).alias("duration_min_hours"),
        F.max(
            F.when(
                F.col("completed"),
                F.col("duration_hours"),
            )
        ).alias("duration_max_hours"),
        F.sum(
            F.when(
                F.col("pending_age_hours").isNotNull(),
                F.col("pending_age_hours"),
            ).otherwise(0.0)
        ).alias("pending_age_sum_hours"),
        F.min(
            F.col("pending_age_hours")
        ).alias("pending_age_min_hours"),
        F.max(
            F.col("pending_age_hours")
        ).alias("pending_age_max_hours"),
        F.sum(
            F.when(
                F.col("inactivity_hours").isNotNull(),
                F.col("inactivity_hours"),
            ).otherwise(0.0)
        ).alias("inactivity_sum_hours"),
    ]

    for days in CLOSE_WINDOWS_DAYS:
        aggregations.extend(
            [
                F.sum(
                    zero_or_value(F.col(f"eligible_{days}d"))
                ).alias(f"eligible_{days}d"),
                F.sum(
                    zero_or_value(
                        F.col(f"closed_within_{days}d")
                    )
                ).alias(f"closed_within_{days}d"),
            ]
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
        aggregations.append(
            F.sum(
                zero_or_value(F.col(key))
            ).alias(key)
        )

    return view_df.groupBy(*KEY_COLUMNS).agg(*aggregations)


def collect_stats(view_df):

    scalar_df = aggregate_stats(view_df)
    duration_bins_df = (
        view_df.filter(F.col("duration_bin").isNotNull())
        .groupBy(*KEY_COLUMNS, "duration_bin")
        .agg(F.count(F.lit(1)).alias("bin_count"))
    )
    backlog_bins_df = (
        view_df.filter(F.col("backlog_bin").isNotNull())
        .groupBy(*KEY_COLUMNS, "backlog_bin")
        .agg(F.count(F.lit(1)).alias("bin_count"))
    )

    stats_by_key = {}

    for row in scalar_df.collect():
        values = row.asDict()
        key = tuple(values[column] for column in KEY_COLUMNS)
        stats = empty_partial_stats()

        for stat_key in STAT_KEYS:
            stats[stat_key] = values[stat_key]

        stats_by_key[key] = stats

    for row in duration_bins_df.collect():
        values = row.asDict()
        key = tuple(values[column] for column in KEY_COLUMNS)
        stats_by_key[key]["duration_bins"][
            values["duration_bin"]
        ] = int(values["bin_count"])

    for row in backlog_bins_df.collect():
        values = row.asDict()
        key = tuple(values[column] for column in KEY_COLUMNS)
        stats_by_key[key]["backlog_bins"][
            values["backlog_bin"]
        ] = int(values["bin_count"])

    return stats_by_key


def main() -> int:

    args = parse_arguments()
    input_path = resolve_direction4_path(
        args.input_dir.expanduser().resolve()
    )
    output_dir = args.output_dir.expanduser().resolve()

    if not input_path.exists():
        raise FileNotFoundError(input_path)

    start_time = time.perf_counter()

    spark = (
        SparkSession.builder
        .appName("NYC311-Efficiency-Spark")
        .config(
            "spark.sql.shuffle.partitions",
            str(args.shuffle_partitions),
        )
        .config("spark.sql.adaptive.enabled", "true")
        .getOrCreate()
    )

    spark.sparkContext.setLogLevel("WARN")

    try:
        raw = spark.read.parquet(str(input_path))

        missing = [
            column
            for column in REQUIRED_INPUT_COLUMNS
            if column not in raw.columns
        ]

        if missing:
            raise ValueError(
                "Direction 4 is missing fields: " + ", ".join(missing)
            )

        prepared = prepare_dataframe(raw, args.snapshot_date)

        exploded = (
            prepared.withColumn(
                "_view",
                F.explode(F.col("_views")),
            )
            .filter(F.col("_view").isNotNull())
            .select(
                F.col("_view.analysis_type").alias("analysis_type"),
                F.col("_view.dimension_1").alias("dimension_1"),
                F.col("_view.dimension_2").alias("dimension_2"),
                F.col("_view.dimension_3").alias("dimension_3"),
                *[
                    column
                    for column in (
                        "completed",
                        "pending",
                        "duration_hours",
                        "pending_age_hours",
                        "inactivity_hours",
                        "duration_bin",
                        "backlog_bin",
                        *[
                            f"eligible_{days}d"
                            for days in CLOSE_WINDOWS_DAYS
                        ],
                        *[
                            f"closed_within_{days}d"
                            for days in CLOSE_WINDOWS_DAYS
                        ],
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
                ],
            )
        )

        if not args.no_cache:
            exploded = exploded.persist(
                StorageLevel.MEMORY_AND_DISK
            )

        stats_by_key = collect_stats(exploded)

        metric_rows = []
        duration_rows = []
        backlog_rows = []
        overall_stats = None

        for key, stats in stats_by_key.items():
            analysis_type, dim1, dim2, dim3 = key
            dimensions = (dim1, dim2, dim3)

            metric_rows.append(
                build_metric_row(
                    analysis_type,
                    dimensions,
                    stats,
                )
            )
            duration_rows.extend(
                duration_bin_rows(
                    analysis_type,
                    dimensions,
                    stats,
                )
            )
            backlog_rows.extend(
                backlog_bin_rows(
                    analysis_type,
                    dimensions,
                    stats,
                )
            )

            if analysis_type == "overall":
                overall_stats = stats

        if overall_stats is None:
            raise RuntimeError("Spark overall aggregate is missing")

        write_parallel_outputs(
            output_dir=output_dir,
            metric_rows=metric_rows,
            duration_rows=duration_rows,
            backlog_rows=backlog_rows,
            overall_stats=overall_stats,
            engine="pyspark",
            snapshot_date=args.snapshot_date.isoformat(),
            input_rows=int(overall_stats["total_requests"]),
        )

        elapsed = time.perf_counter() - start_time

        runtime = {
            "engine": "pyspark",
            "spark_version": spark.version,
            "input_path": str(input_path),
            "output_dir": str(output_dir),
            "snapshot_date": args.snapshot_date.isoformat(),
            "shuffle_partitions": args.shuffle_partitions,
            "cache_enabled": not args.no_cache,
            "input_rows": int(overall_stats["total_requests"]),
            "analysis_types": len(stats_by_key),
            "wall_clock_seconds": elapsed,
            "completed_at": datetime.now().astimezone().isoformat(
                timespec="seconds"
            ),
        }

        from parallel_output import write_json_atomic

        write_json_atomic(
            output_dir / "parallel_runtime.json",
            runtime,
        )

        print(f"Spark runtime seconds: {elapsed:.3f}")
        print(f"Input rows: {int(overall_stats['total_requests']):,}")
        print(f"Analysis groups: {len(stats_by_key):,}")
        print(f"Output: {output_dir}")

        return 0

    finally:
        spark.stop()


if __name__ == "__main__":
    raise SystemExit(main())
