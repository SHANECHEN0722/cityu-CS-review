"""Unit tests for the shared Spark/Hadoop metric contract."""

from __future__ import annotations

import json
import sys
import unittest
from datetime import date
from pathlib import Path


PARALLEL_DIR = Path(__file__).resolve().parents[1]
COMMON_DIR = PARALLEL_DIR / "common"
HADOOP_DIR = PARALLEL_DIR / "hadoop"

sys.path.insert(0, str(COMMON_DIR))
sys.path.insert(0, str(HADOOP_DIR))

from mapper import map_record  # noqa: E402
from parallel_contract import (  # noqa: E402
    build_partial_stats,
    build_record_features,
    empty_partial_stats,
    estimate_quantiles_from_histogram,
    merge_partial_stats,
)
from reducer import reduce_lines  # noqa: E402


class ParallelContractTests(unittest.TestCase):

    def setUp(self) -> None:

        self.snapshot = date(2026, 11, 9)

        self.records = [
            {
                "unique_key": "1",
                "complaint_type": "Noise",
                "descriptor": "Loud",
                "agency": "NYPD",
                "agency_name": "Police",
                "status": "Closed",
                "created_date": "2026-11-01T00:00:00",
                "closed_date": "2026-11-01T10:00:00",
                "resolution_action_updated_date": "2026-11-01T10:00:00",
                "borough_clean": "BROOKLYN",
                "year_month": "2026-11",
                "resolution_hours": 10.0,
            },
            {
                "unique_key": "2",
                "complaint_type": "Noise",
                "descriptor": "Loud",
                "agency": "NYPD",
                "agency_name": "Police",
                "status": "Open",
                "created_date": "2026-10-01T00:00:00",
                "closed_date": None,
                "resolution_action_updated_date": None,
                "borough_clean": "BROOKLYN",
                "year_month": "2026-10",
                "resolution_hours": None,
            },
        ]

    def test_record_features_and_bins(self) -> None:

        completed = build_record_features(
            self.records[0],
            self.snapshot,
        )
        pending = build_record_features(
            self.records[1],
            self.snapshot,
        )

        self.assertTrue(completed["completed"])
        self.assertFalse(completed["pending"])
        self.assertTrue(completed["eligible"][7])
        self.assertTrue(completed["closed_within"][7])
        self.assertEqual(
            completed["duration_bin"],
            "8h-12h",
        )

        self.assertFalse(pending["completed"])
        self.assertTrue(pending["pending"])
        self.assertIsNotNone(pending["pending_age_hours"])
        self.assertIsNotNone(pending["backlog_bin"])

    def test_merge_is_additive(self) -> None:

        total = empty_partial_stats()

        for record in self.records:
            features = build_record_features(
                record,
                self.snapshot,
            )
            total = merge_partial_stats(
                total,
                build_partial_stats(features),
            )

        self.assertEqual(total["total_requests"], 2)
        self.assertEqual(total["completed_requests"], 1)
        self.assertEqual(total["pending_candidates"], 1)
        self.assertAlmostEqual(total["duration_sum_hours"], 10.0)
        self.assertEqual(
            sum(total["duration_bins"].values()),
            1,
        )
        self.assertEqual(
            sum(total["backlog_bins"].values()),
            1,
        )

    def test_mapper_and_reducer_grouping(self) -> None:

        mapped_lines = []

        for record in self.records:
            for key, stats in map_record(record, self.snapshot):
                mapped_lines.append(
                    json.dumps(key, separators=(",", ":"))
                    + "\t"
                    + json.dumps(stats, separators=(",", ":"))
                )

        reduced = list(
            reduce_lines(sorted(mapped_lines))
        )

        overall_line = next(
            line
            for line in reduced
            if line.startswith('["overall"')
        )
        _, value_text = overall_line.split("\t", 1)
        overall = json.loads(value_text)

        self.assertEqual(overall["total_requests"], 2)
        self.assertEqual(overall["completed_requests"], 1)
        self.assertEqual(overall["pending_candidates"], 1)

    def test_histogram_quantile_estimation(self) -> None:

        counts = {
            "0h-0.25h": 0,
            "0.25h-0.5h": 0,
            "0.5h-1h": 0,
            "1h-2h": 10,
            "2h-4h": 10,
            "4h-8h": 0,
            "8h-12h": 0,
            "12h-24h": 0,
            "24h-48h": 0,
            "48h-72h": 0,
            "72h-168h": 0,
            "168h-336h": 0,
            "336h-720h": 0,
            "720h-1440h": 0,
            "1440h-2160h": 0,
            "2160h-4320h": 0,
            "4320h-8760h": 0,
            "8760h-inf": 0,
        }

        from parallel_contract import (
            DURATION_BIN_EDGES_HOURS,
            DURATION_BIN_LABELS,
        )

        estimates = estimate_quantiles_from_histogram(
            counts,
            DURATION_BIN_LABELS,
            DURATION_BIN_EDGES_HOURS,
            (0.5, 0.9),
            maximum=4.0,
        )

        self.assertAlmostEqual(estimates["p50"], 2.0)
        self.assertAlmostEqual(estimates["p90"], 3.6)


if __name__ == "__main__":
    unittest.main()
