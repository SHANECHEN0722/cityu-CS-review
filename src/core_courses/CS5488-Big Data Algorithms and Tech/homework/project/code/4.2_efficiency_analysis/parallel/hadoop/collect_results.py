"""Convert Hadoop reducer output into shared parallel CSV/JSON files."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

COMMON_DIR = Path(__file__).resolve().parents[1] / "common"
sys.path.insert(0, str(COMMON_DIR))

from parallel_contract import (
    backlog_bin_rows,
    build_metric_row,
    duration_bin_rows,
)
from parallel_output import write_parallel_outputs


def parse_arguments() -> argparse.Namespace:

    parser = argparse.ArgumentParser()
    parser.add_argument("--input-dir", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--snapshot-date", required=True)

    return parser.parse_args()


def main() -> int:

    args = parse_arguments()
    input_dir = args.input_dir.expanduser().resolve()
    output_dir = args.output_dir.expanduser().resolve()

    part_files = sorted(input_dir.glob("part-*"))

    if not part_files:
        raise FileNotFoundError(
            f"No reducer part files found in {input_dir}"
        )

    output_dir.mkdir(parents=True, exist_ok=True)

    metric_rows = []
    duration_rows = []
    backlog_rows = []
    overall_stats = None

    for part_file in part_files:
        with part_file.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):

                if not line.strip():
                    continue

                try:
                    key_text, value_text = line.rstrip("\n").split(
                        "\t",
                        1,
                    )
                    key = json.loads(key_text)
                    stats = json.loads(value_text)
                except ValueError as exc:
                    raise ValueError(
                        f"Invalid reducer output: {part_file}:{line_number}"
                    ) from exc

                if len(key) != 4:
                    raise ValueError(
                        f"Invalid group key: {part_file}:{line_number}"
                    )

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
        raise RuntimeError("Overall reducer result is missing")

    write_parallel_outputs(
        output_dir=output_dir,
        metric_rows=metric_rows,
        duration_rows=duration_rows,
        backlog_rows=backlog_rows,
        overall_stats=overall_stats,
        engine="hadoop_streaming",
        snapshot_date=args.snapshot_date,
        input_rows=int(overall_stats["total_requests"]),
    )

    print(f"Reducer part files: {len(part_files)}")
    print(f"Metric rows: {len(metric_rows)}")
    print(f"Output directory: {output_dir}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
