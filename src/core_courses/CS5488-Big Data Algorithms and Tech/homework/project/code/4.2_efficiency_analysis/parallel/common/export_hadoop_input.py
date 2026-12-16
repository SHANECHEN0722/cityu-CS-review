"""Export Direction 4 Parquet data to splittable JSONL for Hadoop Streaming."""

from __future__ import annotations

import argparse
import json
import shutil
from datetime import date, datetime
from pathlib import Path

import pyarrow.dataset as ds

from parallel_contract import REQUIRED_INPUT_COLUMNS


def json_default(value):

    if isinstance(value, (datetime, date)):
        return value.isoformat()

    raise TypeError(f"Cannot serialize {type(value)!r}")


def resolve_direction4_path(path: Path) -> Path:

    if (path / "direction_4_resolution").is_dir():
        return path / "direction_4_resolution"

    return path


def parse_arguments() -> argparse.Namespace:

    parser = argparse.ArgumentParser(
        description="Export Direction 4 Parquet to Hadoop JSONL input."
    )

    parser.add_argument("--input-dir", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument(
        "--rows-per-file",
        type=int,
        default=500_000,
    )
    parser.add_argument("--batch-size", type=int, default=100_000)
    parser.add_argument("--overwrite", action="store_true")

    return parser.parse_args()


def main() -> int:

    args = parse_arguments()
    input_path = resolve_direction4_path(
        args.input_dir.expanduser().resolve()
    )
    output_dir = args.output_dir.expanduser().resolve()

    if not input_path.exists():
        raise FileNotFoundError(input_path)

    if args.batch_size <= 0 or args.rows_per_file <= 0:
        raise ValueError("Row limits must be positive")

    if output_dir.exists():
        if any(output_dir.iterdir()):
            if not args.overwrite:
                raise FileExistsError(
                    "Output directory is not empty. Use --overwrite."
                )
            shutil.rmtree(output_dir)

    output_dir.mkdir(parents=True, exist_ok=True)

    dataset = ds.dataset(str(input_path), format="parquet")

    missing = [
        column
        for column in REQUIRED_INPUT_COLUMNS
        if column not in dataset.schema.names
    ]

    if missing:
        raise ValueError(
            "Direction 4 is missing fields: " + ", ".join(missing)
        )

    expected_rows = dataset.count_rows()
    written_rows = 0
    file_index = 0
    rows_in_file = args.rows_per_file
    handle = None

    try:
        scanner = dataset.scanner(
            columns=list(REQUIRED_INPUT_COLUMNS),
            batch_size=args.batch_size,
        )

        for batch in scanner.to_batches():
            for record in batch.to_pylist():

                if rows_in_file >= args.rows_per_file:
                    if handle is not None:
                        handle.close()

                    file_index += 1
                    output_file = output_dir / (
                        f"part-{file_index:06d}.jsonl"
                    )
                    handle = output_file.open(
                        "w",
                        encoding="utf-8",
                        newline="\n",
                    )
                    rows_in_file = 0

                handle.write(
                    json.dumps(
                        record,
                        ensure_ascii=False,
                        separators=(",", ":"),
                        default=json_default,
                    )
                    + "\n"
                )

                rows_in_file += 1
                written_rows += 1

    finally:
        if handle is not None:
            handle.close()

    if written_rows != expected_rows:
        raise RuntimeError(
            f"Export count mismatch: {written_rows:,} != {expected_rows:,}"
        )

    manifest = {
        "source": str(input_path),
        "output": str(output_dir),
        "input_rows": expected_rows,
        "files": file_index,
        "rows_per_file": args.rows_per_file,
        "format": "uncompressed_jsonl",
    }

    (output_dir / "_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print(f"Exported rows: {written_rows:,}")
    print(f"Output files: {file_index}")
    print(f"Output directory: {output_dir}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
