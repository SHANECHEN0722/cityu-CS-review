"""Local functional simulation of the Hadoop mapper/combiner/reducer.

Use this only when a Hadoop runtime is unavailable. It runs the same mapper
and merging functions in one process; it is not a performance benchmark.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

HADOOP_DIR = Path(__file__).resolve().parent
COMMON_DIR = Path(__file__).resolve().parents[1] / "common"
sys.path.insert(0, str(COMMON_DIR))

from parallel_contract import (  # noqa: E402
    empty_partial_stats,
    merge_partial_stats,
)
from mapper import map_record  # noqa: E402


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
    snapshot_date = date.fromisoformat(args.snapshot_date)

    input_files = sorted(input_dir.glob("*.jsonl"))

    if not input_files:
        raise FileNotFoundError(
            f"No JSONL files found in {input_dir}"
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    stats_by_key = {}
    input_rows = 0

    for input_file in input_files:
        with input_file.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):

                if not line.strip():
                    continue

                try:
                    record = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ValueError(
                        f"Invalid JSON: {input_file}:{line_number}"
                    ) from exc

                input_rows += 1

                for key, stats in map_record(
                    record,
                    snapshot_date,
                ):
                    key_tuple = tuple(key)

                    if key_tuple not in stats_by_key:
                        stats_by_key[key_tuple] = empty_partial_stats()

                    stats_by_key[key_tuple] = merge_partial_stats(
                        stats_by_key[key_tuple],
                        stats,
                    )

    output_file = output_dir / "part-00000"

    with output_file.open("w", encoding="utf-8", newline="\n") as handle:
        for key in sorted(stats_by_key):
            handle.write(
                json.dumps(
                    list(key),
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
                + "\t"
                + json.dumps(
                    stats_by_key[key],
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
                + "\n"
            )

    overall = stats_by_key.get(
        ("overall", "", "", ""),
    )

    if overall is None or overall["total_requests"] != input_rows:
        raise RuntimeError(
            "Local MapReduce simulation failed row-count reconciliation"
        )

    print(f"Input rows: {input_rows:,}")
    print(f"Groups: {len(stats_by_key):,}")
    print(f"Reducer simulation: {output_file}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
