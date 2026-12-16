#!/usr/bin/env python3
"""Hadoop Streaming combiner/reducer for additive efficiency statistics."""

from __future__ import annotations

import json
import sys
from collections.abc import Iterable
from pathlib import Path

COMMON_DIR = Path(__file__).resolve().parents[1] / "common"
sys.path.insert(0, str(COMMON_DIR))

from parallel_contract import (
    empty_partial_stats,
    merge_partial_stats,
)


def reduce_lines(lines: Iterable[str]) -> Iterable[str]:

    current_key = None
    current_value = None

    for line_number, line in enumerate(lines, start=1):

        if not line.strip():
            continue

        try:
            key_text, value_text = line.rstrip("\n").split("\t", 1)
            value = json.loads(value_text)
        except ValueError as exc:
            raise ValueError(
                f"Invalid mapper output at line {line_number}"
            ) from exc

        if current_key is None:
            current_key = key_text
            current_value = value
            continue

        if key_text == current_key:
            current_value = merge_partial_stats(
                current_value,
                value,
            )
            continue

        yield current_key + "\t" + json.dumps(
            current_value,
            ensure_ascii=False,
            separators=(",", ":"),
        )

        current_key = key_text
        current_value = value

    if current_key is not None:
        yield current_key + "\t" + json.dumps(
            current_value,
            ensure_ascii=False,
            separators=(",", ":"),
        )


def main() -> int:

    for line in reduce_lines(sys.stdin):
        print(line)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
