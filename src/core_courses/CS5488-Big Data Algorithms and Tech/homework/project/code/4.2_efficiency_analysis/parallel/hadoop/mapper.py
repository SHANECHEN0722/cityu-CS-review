#!/usr/bin/env python3
"""Hadoop Streaming mapper for NYC 311 efficiency metrics."""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date
from pathlib import Path

COMMON_DIR = Path(__file__).resolve().parents[1] / "common"
sys.path.insert(0, str(COMMON_DIR))

from parallel_contract import (
    build_partial_stats,
    build_record_features,
    build_view_records,
)


def parse_snapshot_date(value: str) -> date:

    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "snapshot date must use YYYY-MM-DD"
        ) from exc


def map_record(
    record: dict,
    snapshot_date: date,
) -> list[tuple[list[str], dict]]:
    """Return all grouping-view key/stat pairs for one input record."""

    features = build_record_features(record, snapshot_date)
    stats = build_partial_stats(features)
    mapped = []

    for view_record in build_view_records(record, features):
        key = [
            view_record["analysis_type"],
            view_record["dimension_1"],
            view_record["dimension_2"],
            view_record["dimension_3"],
        ]
        mapped.append((key, stats))

    return mapped


def main() -> int:

    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--snapshot-date",
        default=os.environ.get("NYC311_SNAPSHOT_DATE"),
    )
    args = parser.parse_args()

    if not args.snapshot_date:
        raise ValueError(
            "--snapshot-date or NYC311_SNAPSHOT_DATE is required"
        )

    snapshot_date = parse_snapshot_date(args.snapshot_date)

    for line_number, line in enumerate(sys.stdin, start=1):

        if not line.strip():
            continue

        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"Invalid JSON at input line {line_number}"
            ) from exc

        for key, stats in map_record(record, snapshot_date):
            print(
                json.dumps(
                    key,
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
                + "\t"
                + json.dumps(
                    stats,
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
            )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
