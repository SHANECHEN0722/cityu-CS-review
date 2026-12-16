"""Unit tests for temporal aggregation and partial-month behavior."""

from __future__ import annotations

import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd


ANALYSIS_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ANALYSIS_DIR))

from temporal_config import TemporalConfig  # noqa: E402
from temporal_engine import TemporalAccumulator  # noqa: E402


class TemporalEngineTests(unittest.TestCase):

    def setUp(self) -> None:

        self.config = TemporalConfig(
            input_dir=Path("unused"),
            output_dir=Path("unused-output"),
            snapshot_date=date(2025, 2, 2),
            batch_size=10,
            top_n_complaints=2,
        )

        self.raw = pd.DataFrame(
            [
                {
                    "unique_key": "1",
                    "complaint_type": "Noise",
                    "agency": "NYPD",
                    "borough_clean": "BROOKLYN",
                    "created_date": "2025-01-01T10:00:00",
                },
                {
                    "unique_key": "2",
                    "complaint_type": "Heat",
                    "agency": "HPD",
                    "borough_clean": "BRONX",
                    "created_date": "2025-01-31T11:00:00",
                },
                {
                    "unique_key": "3",
                    "complaint_type": "Noise",
                    "agency": "NYPD",
                    "borough_clean": "BROOKLYN",
                    "created_date": "2025-02-01T09:00:00",
                },
            ]
        )

    def test_aggregation_reconciles(self) -> None:

        engine = TemporalAccumulator(self.config)
        engine.process_batch(self.raw)
        results = engine.build_results()

        self.assertEqual(results["coverage"]["total_requests"], 3)
        self.assertEqual(
            int(results["daily_trend"]["request_count"].sum()),
            3,
        )
        self.assertEqual(
            int(results["weekday_profile"]["request_count"].sum()),
            3,
        )
        self.assertEqual(
            int(results["hour_profile"]["request_count"].sum()),
            3,
        )
        self.assertEqual(
            int(
                results["top_complaint_monthly"][
                    "request_count"
                ].sum()
            ),
            3,
        )

    def test_complete_and_partial_month_flags(self) -> None:

        engine = TemporalAccumulator(self.config)
        engine.process_batch(self.raw)
        results = engine.build_results()

        monthly = results["monthly_coverage"].set_index("year_month")

        self.assertTrue(monthly.loc["2025-01", "is_complete_month"])
        self.assertFalse(monthly.loc["2025-02", "is_complete_month"])
        self.assertEqual(results["coverage"]["complete_months"], 1)
        self.assertEqual(results["coverage"]["partial_months"], 1)

    def test_invalid_and_future_created_dates_are_excluded(self) -> None:

        extra = pd.concat(
            [
                self.raw,
                pd.DataFrame(
                    [
                        {
                            "unique_key": "4",
                            "complaint_type": "Noise",
                            "agency": "NYPD",
                            "borough_clean": "BROOKLYN",
                            "created_date": "invalid",
                        },
                        {
                            "unique_key": "5",
                            "complaint_type": "Noise",
                            "agency": "NYPD",
                            "borough_clean": "BROOKLYN",
                            "created_date": "2025-02-03T10:00:00",
                        },
                    ]
                ),
            ],
            ignore_index=True,
        )

        engine = TemporalAccumulator(self.config)
        engine.process_batch(extra)
        results = engine.build_results()

        self.assertEqual(results["coverage"]["total_requests"], 3)
        self.assertEqual(
            results["quality"]["invalid_or_missing_created_date"],
            1,
        )
        self.assertEqual(
            results["quality"]["created_after_snapshot_date"],
            1,
        )

    def test_high_demand_uses_finite_rolling_mad(self) -> None:

        rows = []
        key_index = 0
        daily_counts = [
            10,
            12,
            11,
            13,
            9,
            14,
            12,
            10,
            15,
            11,
            13,
            12,
            10,
            14,
            11,
            13,
            12,
            15,
            10,
            11,
            30,
        ]

        for day_offset, count in enumerate(daily_counts, start=1):
            day = pd.Timestamp("2025-01-01") + timedelta(
                days=day_offset - 1
            )

            for hour in range(count):
                key_index += 1
                rows.append(
                    {
                        "unique_key": str(key_index),
                        "complaint_type": "Noise",
                        "agency": "NYPD",
                        "borough_clean": "BROOKLYN",
                        "created_date": (
                            day + timedelta(hours=hour % 24)
                        ).isoformat(),
                    }
                )

        config = TemporalConfig(
            input_dir=Path("unused"),
            output_dir=Path("unused-output"),
            snapshot_date=date(2025, 1, 31),
            batch_size=1000,
            top_n_complaints=1,
            rolling_window_days=20,
            minimum_baseline_days=14,
        )

        engine = TemporalAccumulator(config)
        engine.process_batch(pd.DataFrame(rows))
        results = engine.build_results()
        anomalies = results["high_demand_days"]

        self.assertFalse(anomalies.empty)
        self.assertIn(
            pd.Timestamp("2025-01-21").date(),
            set(anomalies["date"]),
        )
        self.assertGreater(
            float(anomalies["rolling_mad_30d"].dropna().iloc[0]),
            0,
        )
        self.assertTrue(
            np.isfinite(
                float(anomalies["robust_z_score"].dropna().iloc[0])
            )
        )


if __name__ == "__main__":
    unittest.main()
