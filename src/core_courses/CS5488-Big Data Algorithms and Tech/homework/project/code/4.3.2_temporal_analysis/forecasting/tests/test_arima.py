"""Integration and unit tests for the SARIMA forecasting pipeline."""

from __future__ import annotations

import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
import sys

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq


FORECAST_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FORECAST_DIR))

from arima_config import ARIMAConfig, OUTPUT_FILES  # noqa: E402
from arima_pipeline import run_arima_analysis  # noqa: E402
from arima_report import write_arima_outputs  # noqa: E402
from modeling import (  # noqa: E402
    seasonal_naive_forecast,
)
from monthly_series import build_monthly_series  # noqa: E402


class ARIMAForecastTests(unittest.TestCase):

    def _write_monthly_fixture(
        self,
        directory: Path,
        periods: int = 60,
    ) -> Path:

        input_dir = directory / "direction_2_temporal"
        input_dir.mkdir(parents=True)
        rng = np.random.default_rng(11)
        rows = []
        key = 0

        for index, month in enumerate(
            pd.date_range("2020-01-01", periods=periods, freq="MS")
        ):
            trend = index * 0.2
            seasonal = 12 * np.sin(2 * np.pi * index / 12)
            count = max(
                5,
                int(round(100 + trend + seasonal + rng.normal(0, 2))),
            )

            for offset in range(count):
                key += 1
                rows.append(
                    {
                        "unique_key": str(key),
                        "created_date": (
                            month
                            + timedelta(
                                days=offset % month.days_in_month,
                                hours=offset % 24,
                            )
                        ).isoformat(),
                    }
                )

        dataframe = pd.DataFrame(rows)
        dataframe["created_date"] = pd.to_datetime(
            dataframe["created_date"]
        )
        table = pa.Table.from_pandas(dataframe, preserve_index=False)
        pq.write_table(table, input_dir / "part-000001.parquet")

        return input_dir

    def test_seasonal_naive_repeats_previous_year(self) -> None:

        index = pd.date_range(
            "2020-01-01",
            periods=24,
            freq="MS",
        )
        series = pd.Series(np.arange(24, dtype=float), index=index)
        forecast = seasonal_naive_forecast(series, 12)

        np.testing.assert_allclose(
            forecast.to_numpy(),
            series.iloc[-12:].to_numpy(),
        )

    def test_monthly_series_excludes_partial_months(self) -> None:

        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            input_dir = temp_path / "direction_2_temporal"
            input_dir.mkdir()
            dates = pd.to_datetime(
                [
                    "2020-01-15T10:00:00",
                    "2020-02-01T10:00:00",
                    "2020-02-29T10:00:00",
                    "2020-03-15T10:00:00",
                ]
            )
            table = pa.Table.from_pandas(
                pd.DataFrame(
                    {
                        "unique_key": ["1", "2", "3", "4"],
                        "created_date": dates,
                    }
                ),
                preserve_index=False,
            )
            pq.write_table(table, input_dir / "part-000001.parquet")

            config = ARIMAConfig(
                input_dir=input_dir,
                output_dir=temp_path / "output",
                snapshot_date=date(2020, 3, 15),
                minimum_history_months=24,
            )
            complete, coverage, quality = build_monthly_series(config)

            self.assertEqual(
                complete["year_month"].tolist(),
                ["2020-02"],
            )
            self.assertEqual(quality["complete_model_months"], 1)
            self.assertEqual(quality["partial_or_empty_months"], 2)

    def test_end_to_end_forecast_outputs(self) -> None:

        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            input_dir = self._write_monthly_fixture(temp_path)
            config = ARIMAConfig(
                input_dir=input_dir,
                output_dir=temp_path / "forecast_output",
                snapshot_date=date(2024, 12, 31),
                target_year=2025,
                minimum_history_months=36,
                validation_months=12,
                rolling_folds=2,
                recent_window_months=60,
                candidate_models=(
                    (
                        "SARIMA_011_011",
                        (0, 1, 1),
                        (0, 1, 1, 12),
                    ),
                ),
                transformations=("raw",),
                fit_max_iterations=200,
            )

            results = run_arima_analysis(config)

            self.assertTrue(results["selected"]["selected"])
            self.assertEqual(len(results["forecast_annual"]), 1)
            self.assertEqual(
                int(results["forecast_annual"].iloc[0]["target_year"]),
                2025,
            )
            target_months = results["forecast_monthly"].loc[
                results["forecast_monthly"]["month"].str.startswith(
                    "2025-"
                )
            ]
            self.assertEqual(len(target_months), 12)

            write_arima_outputs(results, config, elapsed_seconds=1.0)
            missing = [
                filename
                for filename in OUTPUT_FILES
                if not (config.output_dir / filename).exists()
            ]
            self.assertEqual(missing, [])

            report_zh = (
                config.output_dir / "arima_forecast_report.md"
            ).read_text(encoding="utf-8")
            report_en = (
                config.output_dir / "arima_forecast_report_en.md"
            ).read_text(encoding="utf-8")
            self.assertIn("模型验证", report_zh)
            self.assertIn("预测结果", report_zh)
            self.assertIn("Time-Ordered Validation", report_en)
            self.assertIn("Forecast", report_en)


if __name__ == "__main__":
    unittest.main()
