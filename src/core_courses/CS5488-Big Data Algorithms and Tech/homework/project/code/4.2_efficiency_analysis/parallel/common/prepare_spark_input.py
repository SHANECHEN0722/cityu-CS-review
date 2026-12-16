"""Rewrite Direction 4 timestamps into Spark-compatible millisecond Parquet."""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

import pyarrow as pa
import pyarrow.dataset as ds
import pyarrow.parquet as pq

from parallel_contract import REQUIRED_INPUT_COLUMNS


DATETIME_COLUMNS = (
    "created_date",
    "closed_date",
    "resolution_action_updated_date",
)


def resolve_direction4_path(path: Path) -> Path:

    if (path / "direction_4_resolution").is_dir():
        return path / "direction_4_resolution"

    return path


def parse_arguments() -> argparse.Namespace:

    parser = argparse.ArgumentParser(
        description=(
            "Convert Direction 4 Parquet timestamps from nanoseconds "
            "to milliseconds for Spark compatibility."
        )
    )
    parser.add_argument("--input-dir", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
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

    if args.batch_size <= 0:
        raise ValueError("--batch-size must be positive")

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
    writer = None

    def close_writer():
        nonlocal writer

        if writer is not None:
            writer.close()
            writer = None

    try:
        scanner = dataset.scanner(
            columns=list(REQUIRED_INPUT_COLUMNS),
            batch_size=args.batch_size,
        )

        for batch in scanner.to_batches():
            table = pa.Table.from_batches([batch])

            for column_name in DATETIME_COLUMNS:
                column_index = table.schema.get_field_index(column_name)

                if column_index < 0:
                    continue

                column = table.column(column_index).cast(
                    pa.timestamp("ms")
                )
                table = table.set_column(
                    column_index,
                    pa.field(
                        column_name,
                        pa.timestamp("ms"),
                    ),
                    column,
                )

            if writer is None:
                file_index += 1
                writer = pq.ParquetWriter(
                    output_dir / f"part-{file_index:06d}.parquet",
                    table.schema,
                    compression="snappy",
                )

            writer.write_table(table)
            written_rows += table.num_rows

    finally:
        close_writer()

    if written_rows != expected_rows:
        raise RuntimeError(
            f"Prepared row count mismatch: "
            f"{written_rows:,} != {expected_rows:,}"
        )

    manifest = {
        "source": str(input_path),
        "output": str(output_dir),
        "input_rows": expected_rows,
        "output_rows": written_rows,
        "files": file_index,
        "compression": "snappy",
        "timestamp_unit": "milliseconds",
        "columns": list(REQUIRED_INPUT_COLUMNS),
    }

    (output_dir / "_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print(f"Rows: {written_rows:,}")
    print(f"Files: {file_index}")
    print(f"Output: {output_dir}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
