"""Run an analysis command repeatedly and record wall time and peak memory."""

from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import time
from datetime import datetime
from pathlib import Path

try:
    import psutil
except ImportError:
    psutil = None


def parse_arguments() -> argparse.Namespace:

    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True)
    parser.add_argument("--command", required=True)
    parser.add_argument("--output-json", required=True, type=Path)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--warmup-runs", type=int, default=1)
    parser.add_argument("--cwd", type=Path)
    parser.add_argument("--poll-seconds", type=float, default=0.2)

    return parser.parse_args()


def process_tree_rss(process) -> int:

    if psutil is None:
        return 0

    try:
        root = psutil.Process(process.pid)
        processes = [root, *root.children(recursive=True)]
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return 0

    total = 0

    for child in processes:
        try:
            total += child.memory_info().rss
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    return total


def run_once(
    command: str,
    cwd: Path | None,
    stdout_path: Path,
    stderr_path: Path,
    poll_seconds: float,
) -> dict:

    start = time.perf_counter()
    peak_rss = 0

    with stdout_path.open("w", encoding="utf-8") as stdout_handle:
        with stderr_path.open("w", encoding="utf-8") as stderr_handle:
            process = subprocess.Popen(
                command,
                shell=True,
                cwd=str(cwd) if cwd else None,
                stdout=stdout_handle,
                stderr=stderr_handle,
                text=True,
            )

            while process.poll() is None:
                peak_rss = max(
                    peak_rss,
                    process_tree_rss(process),
                )
                time.sleep(poll_seconds)

    elapsed = time.perf_counter() - start

    return {
        "command": command,
        "exit_code": process.returncode,
        "wall_clock_seconds": elapsed,
        "peak_rss_bytes": peak_rss,
        "stdout_log": str(stdout_path),
        "stderr_log": str(stderr_path),
    }


def main() -> int:

    args = parse_arguments()

    if args.runs < 1 or args.warmup_runs < 0:
        raise ValueError("Invalid run counts")

    output_path = args.output_json.expanduser().resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    log_dir = output_path.parent / f"{args.label}_logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    cwd = args.cwd.expanduser().resolve() if args.cwd else None

    warmups = []
    measured = []
    session_stamp = datetime.now().strftime("%Y%m%dT%H%M%S")

    for index in range(1, args.warmup_runs + 1):
        run_token = f"warmup-{index}-{session_stamp}"
        result = run_once(
            args.command.replace("{run}", run_token),
            cwd,
            log_dir / f"warmup-{index}.stdout.log",
            log_dir / f"warmup-{index}.stderr.log",
            args.poll_seconds,
        )
        warmups.append(result)

        if result["exit_code"] != 0:
            break

    if all(result["exit_code"] == 0 for result in warmups):
        for index in range(1, args.runs + 1):
            run_token = f"measured-{index}-{session_stamp}"
            result = run_once(
                args.command.replace("{run}", run_token),
                cwd,
                log_dir / f"run-{index}.stdout.log",
                log_dir / f"run-{index}.stderr.log",
                args.poll_seconds,
            )
            measured.append(result)

            if result["exit_code"] != 0:
                break

    successful = [
        result
        for result in measured
        if result["exit_code"] == 0
    ]
    times = [
        result["wall_clock_seconds"]
        for result in successful
    ]
    memory = [
        result["peak_rss_bytes"]
        for result in successful
        if result["peak_rss_bytes"]
    ]

    summary = {
        "label": args.label,
        "command": args.command,
        "cwd": str(cwd) if cwd else None,
        "generated_at": datetime.now().astimezone().isoformat(
            timespec="seconds"
        ),
        "warmup_results": warmups,
        "measured_results": measured,
        "successful_runs": len(successful),
        "all_runs_successful": (
            len(successful) == args.runs
            and all(
                result["exit_code"] == 0
                for result in warmups
            )
        ),
        "wall_clock_seconds": {
            "median": statistics.median(times) if times else None,
            "minimum": min(times) if times else None,
            "maximum": max(times) if times else None,
        },
        "peak_rss_bytes": {
            "median": statistics.median(memory) if memory else None,
            "maximum": max(memory) if memory else None,
        },
        "psutil_available": psutil is not None,
    }

    output_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print(
        "Median wall time:",
        summary["wall_clock_seconds"]["median"],
    )
    print("All runs successful:", summary["all_runs_successful"])
    print("Result:", output_path)

    return 0 if summary["all_runs_successful"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
