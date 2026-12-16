"""Compare Spark, Hadoop, and optional serial efficiency outputs."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

import pandas as pd


KEY_COLUMNS = [
    "analysis_type",
    "dimension_1",
    "dimension_2",
    "dimension_3",
]

EXACT_COUNT_COLUMNS = (
    "total_requests",
    "completed_requests",
    "pending_candidates",
    "eligible_1d_requests",
    "closed_within_1d_requests",
    "eligible_7d_requests",
    "closed_within_7d_requests",
    "eligible_30d_requests",
    "closed_within_30d_requests",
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

FLOAT_COLUMNS = (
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
    "closed_within_1d_rate_pct",
    "closed_within_7d_rate_pct",
    "closed_within_30d_rate_pct",
)

QUALITY_COUNTER_KEYS = (
    "total_requests",
    "completed_requests",
    "pending_candidates",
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


def parse_arguments() -> argparse.Namespace:

    parser = argparse.ArgumentParser()
    parser.add_argument("--spark-dir", required=True, type=Path)
    parser.add_argument("--hadoop-dir", required=True, type=Path)
    parser.add_argument("--serial-dir", type=Path)
    parser.add_argument("--output-json", required=True, type=Path)
    parser.add_argument("--relative-tolerance", type=float, default=1e-8)

    return parser.parse_args()


def numbers_close(
    left: Any,
    right: Any,
    tolerance: float,
) -> bool:

    left_missing = left is None or pd.isna(left)
    right_missing = right is None or pd.isna(right)

    if left_missing or right_missing:
        return left_missing and right_missing

    return math.isclose(
        float(left),
        float(right),
        rel_tol=tolerance,
        abs_tol=tolerance,
    )


def load_keyed_table(path: Path) -> pd.DataFrame:

    dataframe = pd.read_csv(path, dtype={
        column: "string" for column in KEY_COLUMNS
    })

    dataframe[KEY_COLUMNS] = dataframe[KEY_COLUMNS].fillna("")

    if dataframe.duplicated(KEY_COLUMNS).any():
        raise ValueError(f"Duplicate group keys in {path}")

    return dataframe.set_index(KEY_COLUMNS, drop=False)


def compare_group_metrics(
    spark: pd.DataFrame,
    hadoop: pd.DataFrame,
    tolerance: float,
) -> dict[str, Any]:

    spark_keys = set(spark.index)
    hadoop_keys = set(hadoop.index)
    errors = []

    if spark_keys != hadoop_keys:
        errors.append(
            {
                "check": "group_key_set",
                "spark_count": len(spark_keys),
                "hadoop_count": len(hadoop_keys),
                "missing_in_spark": sorted(
                    str(key)
                    for key in hadoop_keys - spark_keys
                )[:20],
                "missing_in_hadoop": sorted(
                    str(key)
                    for key in spark_keys - hadoop_keys
                )[:20],
            }
        )

    common_keys = spark_keys & hadoop_keys

    for key in common_keys:
        spark_row = spark.loc[key]
        hadoop_row = hadoop.loc[key]

        for column in EXACT_COUNT_COLUMNS:
            if int(spark_row[column]) != int(hadoop_row[column]):
                errors.append(
                    {
                        "check": "exact_count",
                        "key": list(key),
                        "column": column,
                        "spark": int(spark_row[column]),
                        "hadoop": int(hadoop_row[column]),
                    }
                )

        for column in FLOAT_COLUMNS:
            if not numbers_close(
                spark_row[column],
                hadoop_row[column],
                tolerance,
            ):
                errors.append(
                    {
                        "check": "float",
                        "key": list(key),
                        "column": column,
                        "spark": spark_row[column],
                        "hadoop": hadoop_row[column],
                    }
                )

    return {
        "passed": not errors,
        "spark_groups": len(spark_keys),
        "hadoop_groups": len(hadoop_keys),
        "common_groups": len(common_keys),
        "errors": errors[:100],
        "error_count": len(errors),
    }


def compare_bin_tables(
    spark: pd.DataFrame,
    hadoop: pd.DataFrame,
    bin_column: str,
    count_column: str,
    tolerance: float,
) -> dict[str, Any]:

    keys = KEY_COLUMNS + [bin_column]
    spark = spark.copy()
    hadoop = hadoop.copy()
    spark[keys] = spark[keys].fillna("")
    hadoop[keys] = hadoop[keys].fillna("")
    spark = spark.set_index(keys, drop=False)
    hadoop = hadoop.set_index(keys, drop=False)

    errors = []
    spark_keys = set(spark.index)
    hadoop_keys = set(hadoop.index)

    if spark_keys != hadoop_keys:
        errors.append(
            {
                "check": "bin_key_set",
                "missing_in_spark": len(hadoop_keys - spark_keys),
                "missing_in_hadoop": len(spark_keys - hadoop_keys),
            }
        )

    for key in spark_keys & hadoop_keys:
        if int(spark.loc[key, count_column]) != int(
            hadoop.loc[key, count_column]
        ):
            errors.append(
                {
                    "check": "bin_count",
                    "key": list(key),
                    "spark": int(spark.loc[key, count_column]),
                    "hadoop": int(hadoop.loc[key, count_column]),
                }
            )

        rate_column = (
            "share_of_completed_pct"
            if count_column == "completed_requests"
            else "share_of_pending_pct"
        )

        if not numbers_close(
            spark.loc[key, rate_column],
            hadoop.loc[key, rate_column],
            tolerance,
        ):
            errors.append(
                {
                    "check": "bin_rate",
                    "key": list(key),
                }
            )

    return {
        "passed": not errors,
        "spark_bins": len(spark_keys),
        "hadoop_bins": len(hadoop_keys),
        "errors": errors[:100],
        "error_count": len(errors),
    }


def compare_quality(
    spark: dict[str, Any],
    hadoop: dict[str, Any],
) -> dict[str, Any]:

    errors = []

    for key in QUALITY_COUNTER_KEYS:
        if int(spark.get(key, 0)) != int(hadoop.get(key, 0)):
            errors.append(
                {
                    "key": key,
                    "spark": spark.get(key),
                    "hadoop": hadoop.get(key),
                }
            )

    return {
        "passed": not errors,
        "errors": errors,
        "error_count": len(errors),
    }


def compare_overall_with_serial(
    parallel_overall: pd.Series,
    serial_dir: Path,
    tolerance: float,
) -> dict[str, Any]:

    serial_summary = pd.read_csv(
        serial_dir / "completed_duration_summary.csv"
    ).iloc[0]
    serial_backlog = pd.read_csv(
        serial_dir / "backlog_summary.csv"
    ).iloc[0]

    errors = []

    checks = {
        "total_requests": (
            parallel_overall["total_requests"],
            serial_summary["total_requests"],
        ),
        "completed_requests": (
            parallel_overall["completed_requests"],
            serial_summary["completed_requests"],
        ),
        "pending_candidates": (
            parallel_overall["pending_candidates"],
            serial_summary["pending_candidates"],
        ),
        "completion_rate_pct": (
            parallel_overall["completion_rate_pct"],
            serial_summary["completion_rate_pct"],
        ),
        "eligible_1d_requests": (
            parallel_overall["eligible_1d_requests"],
            serial_summary["eligible_1d_requests"],
        ),
        "closed_within_1d_requests": (
            parallel_overall["closed_within_1d_requests"],
            serial_summary["closed_within_1d_requests"],
        ),
        "eligible_7d_requests": (
            parallel_overall["eligible_7d_requests"],
            serial_summary["eligible_7d_requests"],
        ),
        "closed_within_7d_requests": (
            parallel_overall["closed_within_7d_requests"],
            serial_summary["closed_within_7d_requests"],
        ),
        "eligible_30d_requests": (
            parallel_overall["eligible_30d_requests"],
            serial_summary["eligible_30d_requests"],
        ),
        "closed_within_30d_requests": (
            parallel_overall["closed_within_30d_requests"],
            serial_summary["closed_within_30d_requests"],
        ),
        "pending_age_candidates": (
            parallel_overall["pending_candidates"],
            serial_backlog["pending_candidates"],
        ),
    }

    for name, (left, right) in checks.items():
        if not numbers_close(left, right, tolerance):
            errors.append(
                {
                    "key": name,
                    "parallel": left,
                    "serial": right,
                }
            )

    return {
        "passed": not errors,
        "errors": errors,
        "error_count": len(errors),
        "note": (
            "Serial median/P90 use exact stored durations; parallel "
            "median/P90 use the shared histogram estimator."
        ),
    }


def compare_group_with_serial(
    parallel_metrics: pd.DataFrame,
    analysis_type: str,
    serial_file: Path,
    dimension_mapping: dict[str, str],
    tolerance: float,
) -> dict[str, Any]:

    parallel = parallel_metrics.loc[
        parallel_metrics["analysis_type"] == analysis_type
    ].copy()
    serial = pd.read_csv(serial_file)

    parallel_key_columns = {
        f"dimension_{index + 1}": serial_column
        for index, serial_column in enumerate(
            dimension_mapping.values()
        )
    }

    missing_serial_columns = [
        column
        for column in dimension_mapping.values()
        if column not in serial.columns
    ]

    if missing_serial_columns:
        raise ValueError(
            f"{serial_file} is missing columns: "
            + ", ".join(missing_serial_columns)
        )

    for parallel_column, serial_column in parallel_key_columns.items():
        parallel[serial_column] = (
            parallel[parallel_column]
            .fillna("")
            .astype(str)
        )
        serial[serial_column] = (
            serial[serial_column]
            .fillna("")
            .astype(str)
        )

    serial_dimensions = list(dimension_mapping.values())
    parallel_dimensions = list(parallel_key_columns.values())

    parallel = parallel.set_index(parallel_dimensions, drop=False)
    serial = serial.set_index(serial_dimensions, drop=False)

    parallel_keys = set(parallel.index)
    serial_keys = set(serial.index)
    errors = []

    if parallel_keys != serial_keys:
        errors.append(
            {
                "check": "serial_group_key_set",
                "parallel_count": len(parallel_keys),
                "serial_count": len(serial_keys),
                "missing_in_parallel": sorted(
                    str(key)
                    for key in serial_keys - parallel_keys
                )[:20],
                "missing_in_serial": sorted(
                    str(key)
                    for key in parallel_keys - serial_keys
                )[:20],
            }
        )

    count_columns = [
        column
        for column in EXACT_COUNT_COLUMNS
        if column in parallel.columns and column in serial.columns
    ]

    for key in parallel_keys & serial_keys:
        parallel_row = parallel.loc[key]
        serial_row = serial.loc[key]

        for column in count_columns:
            if int(parallel_row[column]) != int(serial_row[column]):
                errors.append(
                    {
                        "check": "serial_count",
                        "analysis_type": analysis_type,
                        "key": list(key),
                        "column": column,
                        "parallel": int(parallel_row[column]),
                        "serial": int(serial_row[column]),
                    }
                )

        for column in (
            "completion_rate_pct",
            "pending_rate_pct",
            "closed_within_1d_rate_pct",
            "closed_within_7d_rate_pct",
            "closed_within_30d_rate_pct",
        ):
            if (
                column in parallel.columns
                and column in serial.columns
                and not numbers_close(
                    parallel_row[column],
                    serial_row[column],
                    tolerance,
                )
            ):
                errors.append(
                    {
                        "check": "serial_rate",
                        "analysis_type": analysis_type,
                        "key": list(key),
                        "column": column,
                    }
                )

    return {
        "passed": not errors,
        "parallel_groups": len(parallel_keys),
        "serial_groups": len(serial_keys),
        "compared_count_columns": count_columns,
        "errors": errors[:100],
        "error_count": len(errors),
    }


def main() -> int:

    args = parse_arguments()

    spark_metrics = load_keyed_table(
        args.spark_dir / "parallel_group_metrics.csv"
    )
    hadoop_metrics = load_keyed_table(
        args.hadoop_dir / "parallel_group_metrics.csv"
    )

    comparisons = {
        "group_metrics": compare_group_metrics(
            spark_metrics,
            hadoop_metrics,
            args.relative_tolerance,
        ),
        "duration_bins": compare_bin_tables(
            pd.read_csv(
                args.spark_dir / "parallel_duration_bins.csv"
            ),
            pd.read_csv(
                args.hadoop_dir / "parallel_duration_bins.csv"
            ),
            "duration_bin",
            "completed_requests",
            args.relative_tolerance,
        ),
        "backlog_bins": compare_bin_tables(
            pd.read_csv(
                args.spark_dir / "parallel_backlog_bins.csv"
            ),
            pd.read_csv(
                args.hadoop_dir / "parallel_backlog_bins.csv"
            ),
            "backlog_age_bin",
            "pending_candidates",
            args.relative_tolerance,
        ),
        "quality": compare_quality(
            json.loads(
                (args.spark_dir / "parallel_quality_summary.json")
                .read_text(encoding="utf-8")
            ),
            json.loads(
                (args.hadoop_dir / "parallel_quality_summary.json")
                .read_text(encoding="utf-8")
            ),
        ),
    }

    overall = spark_metrics.loc[
        ("overall", "", "", "")
    ]

    if args.serial_dir:
        serial_dir = args.serial_dir.expanduser().resolve()
        comparisons["serial_overall"] = compare_overall_with_serial(
            overall,
            serial_dir,
            args.relative_tolerance,
        )

        serial_group_specs = {
            "complaint_type": (
                "efficiency_by_complaint_type.csv",
                {"dimension_1": "complaint_type"},
            ),
            "complaint_descriptor": (
                "efficiency_by_descriptor.csv",
                {
                    "dimension_1": "complaint_type",
                    "dimension_2": "descriptor",
                },
            ),
            "borough": (
                "efficiency_by_borough.csv",
                {"dimension_1": "borough_clean"},
            ),
            "agency": (
                "efficiency_by_agency.csv",
                {
                    "dimension_1": "agency",
                    "dimension_2": "agency_name",
                },
            ),
            "agency_complaint": (
                "efficiency_by_agency_and_complaint.csv",
                {
                    "dimension_1": "agency",
                    "dimension_2": "agency_name",
                    "dimension_3": "complaint_type",
                },
            ),
            "backlog_complaint": (
                "backlog_by_complaint_type.csv",
                {"dimension_1": "complaint_type"},
            ),
            "backlog_borough": (
                "backlog_by_borough.csv",
                {"dimension_1": "borough_clean"},
            ),
            "backlog_agency": (
                "backlog_by_agency.csv",
                {
                    "dimension_1": "agency",
                    "dimension_2": "agency_name",
                },
            ),
            "backlog_month": (
                "backlog_by_created_month.csv",
                {"dimension_1": "created_month"},
            ),
        }

        for analysis_type, (file_name, mapping) in (
            serial_group_specs.items()
        ):
            comparisons[f"serial_{analysis_type}"] = (
                compare_group_with_serial(
                    spark_metrics,
                    analysis_type,
                    serial_dir / file_name,
                    mapping,
                    args.relative_tolerance,
                )
            )

    passed = all(
        result["passed"]
        for result in comparisons.values()
    )

    payload = {
        "passed": passed,
        "spark_dir": str(args.spark_dir.resolve()),
        "hadoop_dir": str(args.hadoop_dir.resolve()),
        "serial_dir": (
            str(args.serial_dir.resolve())
            if args.serial_dir
            else None
        ),
        "comparisons": comparisons,
    }

    output_path = args.output_json.expanduser().resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print(f"Comparison passed: {passed}")
    print(f"Result: {output_path}")

    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
