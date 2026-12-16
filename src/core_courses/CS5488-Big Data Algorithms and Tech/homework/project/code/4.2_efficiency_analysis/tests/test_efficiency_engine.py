"""Unit tests for core efficiency semantics using a small fixture."""

from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path

import pandas as pd


ANALYSIS_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ANALYSIS_DIR))

from efficiency_config import EfficiencyConfig  # noqa: E402
from efficiency_engine import (  # noqa: E402
    EfficiencyEngine,
    validate_results,
)


class EfficiencyEngineTests(unittest.TestCase):

    def setUp(self) -> None:

        self.config = EfficiencyConfig(
            input_dir=Path("unused"),
            output_dir=Path("unused-output"),
            snapshot_date=date(2026, 11, 9),
            batch_size=10,
            min_group_size=2,
        )

        self.raw = pd.DataFrame(
            [
                {
                    "unique_key": "1",
                    "complaint_type": "A",
                    "descriptor": "Loud",
                    "agency": "AG1",
                    "agency_name": "Agency One",
                    "status": "Closed",
                    "created_date": "2026-11-01T00:00:00",
                    "closed_date": "2026-11-01T10:00:00",
                    "resolution_action_updated_date": "2026-11-01T10:00:00",
                    "borough_clean": "BROOKLYN",
                    "year_month": "2026-11",
                    "has_closed_date": True,
                    "is_pending": False,
                    "resolution_hours": 10.0,
                },
                {
                    "unique_key": "2",
                    "complaint_type": "B",
                    "descriptor": "Slow",
                    "agency": "AG2",
                    "agency_name": "Agency Two",
                    "status": "Closed",
                    "created_date": "2026-10-01T00:00:00",
                    "closed_date": "2026-10-10T08:00:00",
                    "resolution_action_updated_date": "2026-10-10T08:00:00",
                    "borough_clean": "QUEENS",
                    "year_month": "2026-10",
                    "has_closed_date": True,
                    "is_pending": False,
                    "resolution_hours": 200.0,
                },
                {
                    "unique_key": "3",
                    "complaint_type": "B",
                    "descriptor": "Slow",
                    "agency": "AG2",
                    "agency_name": "Agency Two",
                    "status": "Open",
                    "created_date": "2026-10-20T00:00:00",
                    "closed_date": None,
                    "resolution_action_updated_date": "2026-10-25T00:00:00",
                    "borough_clean": "QUEENS",
                    "year_month": "2026-10",
                    "has_closed_date": False,
                    "is_pending": True,
                    "resolution_hours": None,
                },
                {
                    "unique_key": "4",
                    "complaint_type": "A",
                    "descriptor": "Loud",
                    "agency": "AG1",
                    "agency_name": "Agency One",
                    "status": "Closed",
                    "created_date": "2026-11-02T00:00:00",
                    "closed_date": "2026-11-01T00:00:00",
                    "resolution_action_updated_date": "2026-11-01T00:00:00",
                    "borough_clean": "BROOKLYN",
                    "year_month": "2026-11",
                    "has_closed_date": True,
                    "is_pending": False,
                    "resolution_hours": 24.0,
                },
                {
                    "unique_key": "5",
                    "complaint_type": "A",
                    "descriptor": "Loud",
                    "agency": "AG1",
                    "agency_name": "Agency One",
                    "status": "Closed",
                    "created_date": "2026-09-01T00:00:00",
                    "closed_date": None,
                    "resolution_action_updated_date": None,
                    "borough_clean": "BROOKLYN",
                    "year_month": "2026-09",
                    "has_closed_date": False,
                    "is_pending": True,
                    "resolution_hours": None,
                },
            ]
        )

    def test_core_task_semantics(self) -> None:

        engine = EfficiencyEngine(self.config)
        engine.process_batch(self.raw)
        results = engine.build_results()
        validate_results(results, self.config)

        overall = results["overall"]

        self.assertEqual(overall["total_requests"], 5)
        self.assertEqual(overall["completed_requests"], 2)
        self.assertEqual(overall["pending_candidates"], 2)
        self.assertAlmostEqual(overall["p50_hours"], 105.0)

        # The closed-before-created record is excluded from completed
        # durations but retained in the audit count.
        quality = results["data_quality"]
        self.assertEqual(quality["closed_before_created"], 1)
        self.assertEqual(
            quality["closed_status_without_closed_date"],
            1,
        )

        complaint = results["efficiency_groups"][
            "complaint_type"
        ].set_index("complaint_type")

        self.assertEqual(complaint.loc["A", "total_requests"], 3)
        self.assertEqual(complaint.loc["A", "completed_requests"], 1)
        self.assertEqual(complaint.loc["A", "pending_candidates"], 1)

    def test_window_denominators_and_backlog(self) -> None:

        engine = EfficiencyEngine(self.config)
        engine.process_batch(self.raw)
        results = engine.build_results()
        validate_results(results, self.config)

        overall = results["overall"]

        # For 7-day closure, all five requests are old enough at the
        # 2026-11-10 cutoff. Only the 10-hour duration is within 7 days.
        self.assertEqual(overall["eligible_7d_requests"], 5)
        self.assertEqual(overall["closed_within_7d_requests"], 1)
        self.assertAlmostEqual(
            overall["closed_within_7d_rate_pct"],
            20.0,
        )

        backlog = results["overall_backlog"]
        self.assertEqual(backlog["pending_candidates"], 2)
        self.assertEqual(backlog["age_bucket_8-30 days"], 1)
        self.assertEqual(backlog["age_bucket_31-90 days"], 1)
        self.assertEqual(backlog["missing_update_date_count"], 1)


if __name__ == "__main__":
    unittest.main()
