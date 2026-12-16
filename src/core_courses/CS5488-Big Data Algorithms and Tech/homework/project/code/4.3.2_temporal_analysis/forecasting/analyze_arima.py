"""Command-line entry point for 4.3.2 SARIMA forecasting."""

from __future__ import annotations

import argparse
import time
from datetime import date
from pathlib import Path

from arima_config import ARIMAConfig
from arima_pipeline import run_arima_analysis
from arima_report import write_arima_outputs


def parse_date(value: str) -> date:

    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "snapshot date must use YYYY-MM-DD"
        ) from exc


def parse_arguments() -> argparse.Namespace:

    parser = argparse.ArgumentParser(
        description="Fit low-order SARIMA models to NYC 311 monthly data."
    )
    parser.add_argument("--input-dir", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--snapshot-date", required=True, type=parse_date)
    parser.add_argument("--target-year", type=int)
    parser.add_argument("--batch-size", type=int, default=100_000)
    parser.add_argument("--minimum-history-months", type=int, default=36)
    parser.add_argument("--validation-months", type=int, default=12)
    parser.add_argument("--rolling-folds", type=int, default=3)
    parser.add_argument("--recent-window-months", type=int, default=60)
    parser.add_argument("--fit-max-iterations", type=int, default=200)

    return parser.parse_args()


def main() -> int:

    args = parse_arguments()
    config = ARIMAConfig(
        input_dir=args.input_dir,
        output_dir=args.output_dir,
        snapshot_date=args.snapshot_date,
        target_year=args.target_year,
        batch_size=args.batch_size,
        minimum_history_months=args.minimum_history_months,
        validation_months=args.validation_months,
        rolling_folds=args.rolling_folds,
        recent_window_months=args.recent_window_months,
        fit_max_iterations=args.fit_max_iterations,
    )

    print("=" * 72)
    print("NYC 311 4.3.2 SARIMA Forecast")
    print("=" * 72)
    print(f"Input: {config.input_dir.resolve()}")
    print(f"Output: {config.output_dir.resolve()}")
    print(f"Snapshot date: {config.snapshot_date.isoformat()}")

    start = time.perf_counter()
    results = run_arima_analysis(config)
    elapsed = time.perf_counter() - start
    paths = write_arima_outputs(results, config, elapsed)

    selected = results["selected"]

    print("Analysis completed.")
    print(
        "Complete modeling months: "
        f"{results['quality']['complete_model_months']}"
    )
    print(f"Elapsed seconds: {elapsed:.2f}")

    if selected.get("selected"):
        print(f"Selected model: {selected['model_name']}")
        print(
            "Target year: "
            f"{selected['forecast_target_year']}"
        )
    else:
        print(f"Forecast skipped: {selected.get('reason')}")

    print(f"Chinese report: {paths['report_zh'].resolve()}")
    print(f"English report: {paths['report_en'].resolve()}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
