"""4.3.2 command-line entry point for NYC 311 temporal analysis."""

from __future__ import annotations

import argparse
import time
from datetime import date
from pathlib import Path

from temporal_config import TemporalConfig
from temporal_engine import scan_temporal
from temporal_report import write_temporal_outputs


def parse_date(value: str) -> date:

    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "snapshot date must use YYYY-MM-DD"
        ) from exc


def parse_arguments() -> argparse.Namespace:

    parser = argparse.ArgumentParser(
        description="Analyze NYC 311 temporal patterns."
    )
    parser.add_argument("--input-dir", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--snapshot-date", required=True, type=parse_date)
    parser.add_argument("--batch-size", type=int, default=100_000)
    parser.add_argument("--top-n-complaints", type=int, default=10)
    parser.add_argument("--rolling-window-days", type=int, default=30)
    parser.add_argument("--minimum-baseline-days", type=int, default=14)
    parser.add_argument("--robust-z-threshold", type=float, default=3.5)
    parser.add_argument("--high-demand-ratio", type=float, default=1.5)

    return parser.parse_args()


def main() -> int:

    args = parse_arguments()
    config = TemporalConfig(
        input_dir=args.input_dir,
        output_dir=args.output_dir,
        snapshot_date=args.snapshot_date,
        batch_size=args.batch_size,
        top_n_complaints=args.top_n_complaints,
        rolling_window_days=args.rolling_window_days,
        minimum_baseline_days=args.minimum_baseline_days,
        robust_z_threshold=args.robust_z_threshold,
        high_demand_ratio=args.high_demand_ratio,
    )

    start = time.perf_counter()

    print("=" * 68)
    print("NYC 311 Temporal Pattern Analysis")
    print("=" * 68)
    print(f"Input: {config.input_dir.resolve()}")
    print(f"Output: {config.output_dir.resolve()}")
    print(f"Snapshot date: {config.snapshot_date.isoformat()}")

    results, input_rows = scan_temporal(config)
    elapsed = time.perf_counter() - start

    outputs = write_temporal_outputs(
        results=results,
        config=config,
        input_rows=input_rows,
        elapsed_seconds=elapsed,
    )

    print("Analysis completed.")
    print(f"Input rows: {input_rows:,}")
    print(
        "Valid requests: "
        f"{results['coverage']['total_requests']:,}"
    )
    print(f"Elapsed seconds: {elapsed:.2f}")
    print(f"Chinese report: {outputs['report_zh'].resolve()}")
    print(f"English report: {outputs['report_en'].resolve()}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
