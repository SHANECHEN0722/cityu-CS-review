"""Stationarity and autocorrelation diagnostics for monthly request data."""

from __future__ import annotations

import warnings
from typing import Any

import numpy as np
import pandas as pd
from statsmodels.tsa.stattools import acf, adfuller, kpss, pacf


def series_from_monthly(monthly: pd.DataFrame) -> pd.Series:

    series = pd.Series(
        monthly["daily_average_requests"].astype(float).to_numpy(),
        index=pd.DatetimeIndex(
            pd.to_datetime(monthly["month"]),
            freq="MS",
        ),
        name="daily_average_requests",
    )

    return series.sort_index()


def stationarity_tests(series: pd.Series) -> pd.DataFrame:
    """Run ADF and KPSS on raw and differenced variants."""

    variants = {
        "raw": series,
        "first_difference": series.diff().dropna(),
        "seasonal_difference_12": series.diff(12).dropna(),
        "first_and_seasonal_difference": (
            series.diff(12).diff().dropna()
        ),
    }

    rows = []

    for name, values in variants.items():
        row = {
            "variant": name,
            "observations": int(values.size),
            "adf_statistic": None,
            "adf_pvalue": None,
            "kpss_statistic": None,
            "kpss_pvalue": None,
            "error": None,
        }

        if values.size < 8 or values.nunique() < 2:
            row["error"] = "insufficient variation"
            rows.append(row)
            continue

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")

            try:
                adf_result = adfuller(values, autolag="AIC")
                row["adf_statistic"] = float(adf_result[0])
                row["adf_pvalue"] = float(adf_result[1])

                kpss_result = kpss(
                    values,
                    regression="c",
                    nlags="auto",
                )
                row["kpss_statistic"] = float(kpss_result[0])
                row["kpss_pvalue"] = float(kpss_result[1])
            except Exception as exc:
                row["error"] = str(exc)

        rows.append(row)

    return pd.DataFrame(rows)


def acf_pacf_table(
    series: pd.Series,
    max_lag: int = 24,
) -> pd.DataFrame:

    values = (
        series.diff(12)
        .diff()
        .dropna()
        .to_numpy(dtype=float)
    )

    if values.size < 4:
        return pd.DataFrame(
            columns=["lag", "acf", "pacf"]
        )

    adjusted_lag = min(max_lag, max(1, values.size // 2 - 1))
    acf_values = acf(
        values,
        nlags=adjusted_lag,
        fft=False,
    )
    pacf_values = pacf(
        values,
        nlags=adjusted_lag,
        method="ywm",
    )

    return pd.DataFrame(
        {
            "lag": np.arange(len(acf_values)),
            "acf": acf_values,
            "pacf": (
                np.pad(
                    pacf_values,
                    (0, len(acf_values) - len(pacf_values)),
                    constant_values=np.nan,
                )
            ),
        }
    )


def diagnostics_summary(
    tests: pd.DataFrame,
) -> dict[str, Any]:

    def get_row(variant: str) -> dict[str, Any]:

        matches = tests.loc[tests["variant"] == variant]
        return (
            matches.iloc[0].to_dict()
            if not matches.empty
            else {}
        )

    raw = get_row("raw")
    first = get_row("first_difference")
    seasonal = get_row("seasonal_difference_12")

    return {
        "raw_adf_pvalue": raw.get("adf_pvalue"),
        "raw_kpss_pvalue": raw.get("kpss_pvalue"),
        "first_difference_adf_pvalue": first.get("adf_pvalue"),
        "first_difference_kpss_pvalue": first.get("kpss_pvalue"),
        "seasonal_difference_adf_pvalue": seasonal.get("adf_pvalue"),
        "seasonal_difference_kpss_pvalue": seasonal.get("kpss_pvalue"),
        "note": (
            "Low ADF p-values support stationarity; "
            "high KPSS p-values support stationarity. "
            "The tests are descriptive, not the sole model-selection rule."
        ),
    }
