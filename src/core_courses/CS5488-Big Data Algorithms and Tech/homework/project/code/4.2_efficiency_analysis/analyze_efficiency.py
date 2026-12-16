"""Command-line entry point for NYC 311 processing-efficiency analysis."""

from __future__ import annotations

import argparse
import sys
import time
from datetime import date
from pathlib import Path

from efficiency_config import EfficiencyConfig
from efficiency_engine import scan_direction4
from efficiency_report import write_analysis_outputs


def parse_date(value: str) -> date:

    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "snapshot date must use YYYY-MM-DD"
        ) from exc


def parse_arguments() -> argparse.Namespace:

    parser = argparse.ArgumentParser(
        description=(
            "Analyze NYC 311 Direction 4 processing efficiency data."
        )
    )

    parser.add_argument(
        "--input-dir",
        required=True,
        type=Path,
        help=(
            "Direction 4 Parquet directory, or a parent directory "
            "containing direction_4_resolution."
        ),
    )

    parser.add_argument(
        "--output-dir",
        required=True,
        type=Path,
        help="Directory for CSV, JSON, and Markdown outputs.",
    )

    parser.add_argument(
        "--snapshot-date",
        required=True,
        type=parse_date,
        help=(
            "Data snapshot date in YYYY-MM-DD format. "
            "Ages use the end of this date."
        ),
    )

    parser.add_argument(
        "--batch-size",
        type=int,
        default=100_000,
        help="PyArrow scanner batch size (default: 100000).",
    )

    parser.add_argument(
        "--min-group-size",
        type=int,
        default=100,
        help=(
            "Minimum completed-request sample size for ranking a group "
            "(default: 100)."
        ),
    )

    return parser.parse_args()


def main() -> int:

    args = parse_arguments()

    config = EfficiencyConfig(
        input_dir=args.input_dir,
        output_dir=args.output_dir,
        snapshot_date=args.snapshot_date,
        batch_size=args.batch_size,
        min_group_size=args.min_group_size,
    )

    start_time = time.perf_counter()

    print("=" * 72)
    print("NYC 311 Government Processing Efficiency Analysis")
    print("=" * 72)
    print(f"Input: {config.input_dir.resolve()}")
    print(f"Output: {config.output_dir.resolve()}")
    print(f"Snapshot date: {config.snapshot_date.isoformat()}")
    print(f"Batch size: {config.batch_size:,}")
    print(f"Minimum ranking sample: {config.min_group_size:,}")
    print()

    results, input_rows = scan_direction4(config)

    elapsed_seconds = time.perf_counter() - start_time

    output_paths = write_analysis_outputs(
        results=results,
        config=config,
        input_rows=input_rows,
        elapsed_seconds=elapsed_seconds,
    )

    overall = results["overall"]
    backlog = results["overall_backlog"]

    print("Analysis completed.")
    print(f"Rows processed: {input_rows:,}")
    print(
        "Completed requests: "
        f"{overall['completed_requests']:,}"
    )
    print(
        "Pending candidates: "
        f"{backlog['pending_candidates']:,}"
    )
    print(f"Elapsed time: {elapsed_seconds:.2f} seconds")
    print(f"Chinese report: {output_paths['report_path'].resolve()}")
    print(f"English report: {output_paths['report_path_en'].resolve()}")
    print(f"Quality summary: {output_paths['quality_path'].resolve()}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
