"""SARIMA model fitting, validation, selection, backtesting, and forecasts."""

from __future__ import annotations

import ast
import time
import warnings
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
from statsmodels.tsa.statespace.sarimax import SARIMAX

from arima_config import ARIMAConfig


CANDIDATE_COLUMNS = (
    "window_name",
    "window_start",
    "window_end",
    "model_family",
    "model_name",
    "transform",
    "order",
    "seasonal_order",
    "success",
    "error",
    "fit_seconds",
    "aic",
    "aicc",
    "bic",
    "parameter_count",
    "converged",
    "validation_mae",
    "validation_rmse",
    "validation_smape_pct",
)

BACKTEST_COLUMNS = (
    "fold",
    "model_family",
    "model_name",
    "transform",
    "training_start",
    "training_end",
    "validation_start",
    "validation_end",
    "mae",
    "rmse",
    "smape_pct",
)


@dataclass
class FittedModel:
    result: Any
    transform: str
    order: tuple[int, int, int]
    seasonal_order: tuple[int, int, int, int]
    model_name: str
    fit_seconds: float


def transform_series(series: pd.Series, transform: str) -> pd.Series:

    if transform == "raw":
        return series.astype(float)

    if transform == "log1p":
        return np.log1p(series.astype(float))

    raise ValueError(f"Unsupported transform: {transform}")


def inverse_transform(values, transform: str):

    values = np.asarray(values, dtype=float)

    if transform == "log1p":
        return np.expm1(values)

    return values


def forecast_metrics(
    actual: pd.Series,
    forecast: pd.Series,
) -> dict[str, float]:

    actual, forecast = actual.align(forecast, join="inner")
    errors = actual.astype(float) - forecast.astype(float)
    mae = float(np.mean(np.abs(errors)))
    rmse = float(np.sqrt(np.mean(np.square(errors))))
    denominator = (
        np.abs(actual.astype(float))
        + np.abs(forecast.astype(float))
    ) / 2.0
    ratio = np.divide(
        np.abs(errors),
        denominator,
        out=np.zeros_like(errors, dtype=float),
        where=denominator.to_numpy(dtype=float) != 0,
    )

    return {
        "mae": mae,
        "rmse": rmse,
        "smape_pct": float(np.mean(ratio) * 100),
    }


def fit_sarima(
    series: pd.Series,
    order: tuple[int, int, int],
    seasonal_order: tuple[int, int, int, int],
    transform: str,
    model_name: str,
    max_iterations: int,
) -> FittedModel:

    transformed = transform_series(series, transform)
    start = time.perf_counter()

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        model = SARIMAX(
            transformed,
            order=order,
            seasonal_order=seasonal_order,
            trend="c",
            enforce_stationarity=False,
            enforce_invertibility=False,
        )
        result = model.fit(
            disp=False,
            maxiter=max_iterations,
            low_memory=True,
        )

    return FittedModel(
        result=result,
        transform=transform,
        order=order,
        seasonal_order=seasonal_order,
        model_name=model_name,
        fit_seconds=time.perf_counter() - start,
    )


def seasonal_naive_forecast(
    training: pd.Series,
    steps: int,
) -> pd.Series:

    if len(training) < 12:
        raise ValueError(
            "At least 12 training months are required for seasonal naive"
        )

    values = training.iloc[-12:].to_numpy(dtype=float)
    repeated = [
        values[index % 12]
        for index in range(steps)
    ]
    index = pd.date_range(
        training.index[-1] + pd.offsets.MonthBegin(1),
        periods=steps,
        freq="MS",
    )

    return pd.Series(repeated, index=index)


def same_month_mean_forecast(
    training: pd.Series,
    steps: int,
) -> pd.Series:

    index = pd.date_range(
        training.index[-1] + pd.offsets.MonthBegin(1),
        periods=steps,
        freq="MS",
    )
    values = []
    fallback = float(training.mean())

    for month in index.month:
        historical = training.loc[training.index.month == month]
        values.append(
            float(historical.mean())
            if not historical.empty
            else fallback
        )

    return pd.Series(values, index=index)


def sarima_forecast_values(
    fitted: FittedModel,
    steps: int,
) -> pd.Series:

    forecast = fitted.result.get_forecast(steps=steps)
    mean = inverse_transform(
        forecast.predicted_mean,
        fitted.transform,
    )

    return pd.Series(
        np.clip(mean, 0, None),
        index=forecast.predicted_mean.index,
        name="forecast_daily_average",
    )


def _model_information(
    fitted: FittedModel,
    training_size: int,
) -> dict[str, float | int | bool | None]:

    result = fitted.result
    parameter_count = len(result.params)

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        aic = float(result.aic)
        bic = float(result.bic)

    denominator = training_size - parameter_count - 1
    aicc = (
        aic
        + 2 * parameter_count * (parameter_count + 1) / denominator
        if denominator > 0
        else None
    )
    fit_details = getattr(result, "mle_retvals", None) or {}
    converged = bool(fit_details.get("converged", True))

    return {
        "aic": aic,
        "aicc": aicc,
        "bic": bic,
        "parameter_count": parameter_count,
        "converged": converged,
    }


def training_windows(
    series: pd.Series,
    config: ARIMAConfig,
) -> dict[str, pd.Series]:

    windows = {}

    if len(series) >= config.minimum_history_months:
        windows["full_history"] = series

    post_anomaly_start = pd.Timestamp(
        config.post_anomaly_start.isoformat()
    )
    post_anomaly = series.loc[series.index >= post_anomaly_start]

    if len(post_anomaly) >= config.minimum_history_months:
        windows["post_2022"] = post_anomaly

    recent = series.iloc[-config.recent_window_months:]

    if len(recent) >= config.minimum_history_months:
        windows["recent_60m"] = recent

    unique_windows = {}

    for name, values in windows.items():
        signature = (
            values.index[0],
            values.index[-1],
            len(values),
        )

        if not any(
            (
                existing.index[0],
                existing.index[-1],
                len(existing),
            )
            == signature
            for existing in unique_windows.values()
        ):
            unique_windows[name] = values

    return unique_windows


def evaluate_candidates(
    series: pd.Series,
    config: ARIMAConfig,
) -> tuple[pd.DataFrame, dict[str, Any] | None]:
    """Evaluate baselines and candidate SARIMA models on a 12-month holdout."""

    windows = training_windows(series, config)

    if not windows:
        return pd.DataFrame(columns=CANDIDATE_COLUMNS), None

    rows = []

    for window_name, window_series in windows.items():
        if len(window_series) < (
            config.validation_months + 12
        ):
            continue

        training = window_series.iloc[:-config.validation_months]
        validation = window_series.iloc[-config.validation_months:]

        baseline_forecasts = {
            "seasonal_naive": seasonal_naive_forecast(
                training,
                len(validation),
            ),
            "same_month_mean": same_month_mean_forecast(
                training,
                len(validation),
            ),
        }

        for model_name, forecast in baseline_forecasts.items():
            metrics = forecast_metrics(validation, forecast)
            rows.append(
                {
                    "window_name": window_name,
                    "window_start": window_series.index[0],
                    "window_end": window_series.index[-1],
                    "model_family": "baseline",
                    "model_name": model_name,
                    "transform": None,
                    "order": None,
                    "seasonal_order": None,
                    "success": True,
                    "error": None,
                    "fit_seconds": 0.0,
                    "aic": None,
                    "aicc": None,
                    "bic": None,
                    "parameter_count": None,
                    "converged": True,
                    "validation_mae": metrics["mae"],
                    "validation_rmse": metrics["rmse"],
                    "validation_smape_pct": metrics["smape_pct"],
                }
            )

        for transform in config.transformations:
            for model_name, order, seasonal_order in config.candidate_models:
                row = {
                    "window_name": window_name,
                    "window_start": window_series.index[0],
                    "window_end": window_series.index[-1],
                    "model_family": "sarima",
                    "model_name": model_name,
                    "transform": transform,
                    "order": str(order),
                    "seasonal_order": str(seasonal_order),
                    "success": False,
                    "error": None,
                    "fit_seconds": None,
                    "aic": None,
                    "aicc": None,
                    "bic": None,
                    "parameter_count": None,
                    "converged": False,
                    "validation_mae": None,
                    "validation_rmse": None,
                    "validation_smape_pct": None,
                }

                try:
                    fitted = fit_sarima(
                        training,
                        order,
                        seasonal_order,
                        transform,
                        model_name,
                        config.fit_max_iterations,
                    )
                    forecast = sarima_forecast_values(
                        fitted,
                        len(validation),
                    )
                    metrics = forecast_metrics(validation, forecast)
                    information = _model_information(
                        fitted,
                        len(training),
                    )
                    row.update(
                        {
                            "success": True,
                            "fit_seconds": fitted.fit_seconds,
                            **information,
                            "validation_mae": metrics["mae"],
                            "validation_rmse": metrics["rmse"],
                            "validation_smape_pct": metrics[
                                "smape_pct"
                            ],
                        }
                    )
                except Exception as exc:
                    row["error"] = str(exc)[:500]

                rows.append(row)

    candidates = pd.DataFrame(rows, columns=CANDIDATE_COLUMNS)

    if candidates.empty:
        return candidates, None

    eligible = candidates.loc[
        candidates["success"]
        & candidates["validation_smape_pct"].notna()
        & candidates["validation_mae"].notna()
    ].sort_values(
        ["validation_smape_pct", "validation_mae"],
        ascending=True,
    )

    if eligible.empty:
        return candidates, None

    best = eligible.iloc[0].to_dict()

    if best["model_family"] == "sarima":
        best["order"] = ast.literal_eval(best["order"])
        best["seasonal_order"] = ast.literal_eval(
            best["seasonal_order"],
        )
        best["convergence_warning"] = not bool(best["converged"])

    return candidates, best


def rolling_backtest(
    series: pd.Series,
    selected: dict[str, Any],
    config: ARIMAConfig,
) -> pd.DataFrame:

    window_name = selected["window_name"]
    windows = training_windows(series, config)
    window_series = windows[window_name]
    rows = []

    for fold in range(config.rolling_folds):
        test_end = len(window_series) - fold * config.validation_months
        test_start = test_end - config.validation_months
        training_end = test_start

        if training_end < config.validation_months:
            break

        training = window_series.iloc[:training_end]
        validation = window_series.iloc[test_start:test_end]

        if selected["model_family"] == "sarima":
            forecast = sarima_forecast_values(
                fit_sarima(
                    training,
                    selected["order"],
                    selected["seasonal_order"],
                    selected["transform"],
                    selected["model_name"],
                    config.fit_max_iterations,
                ),
                len(validation),
            )
        elif selected["model_name"] == "seasonal_naive":
            forecast = seasonal_naive_forecast(
                training,
                len(validation),
            )
        else:
            forecast = same_month_mean_forecast(
                training,
                len(validation),
            )

        metrics = forecast_metrics(validation, forecast)
        rows.append(
            {
                "fold": fold + 1,
                "model_family": selected["model_family"],
                "model_name": selected["model_name"],
                "transform": selected.get("transform"),
                "training_start": training.index[0],
                "training_end": training.index[-1],
                "validation_start": validation.index[0],
                "validation_end": validation.index[-1],
                **metrics,
            }
        )

    return pd.DataFrame(rows, columns=BACKTEST_COLUMNS)


def forecast_to_target_year(
    series: pd.Series,
    selected: dict[str, Any],
    config: ARIMAConfig,
) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:

    last_month = pd.Period(series.index[-1], freq="M")
    target_year = (
        config.target_year
        if config.target_year is not None
        else last_month.year + 1
    )

    if target_year <= last_month.year:
        raise ValueError(
            "target_year must be later than the last complete year"
        )

    target_end = pd.Period(f"{target_year}-12", freq="M")
    steps = target_end.ordinal - last_month.ordinal
    windows = training_windows(series, config)
    window_series = windows[selected["window_name"]]

    monthly = None

    if selected["model_family"] == "sarima":
        fitted = fit_sarima(
            window_series,
            selected["order"],
            selected["seasonal_order"],
            selected["transform"],
            selected["model_name"],
            config.fit_max_iterations,
        )
        forecast_result = fitted.result.get_forecast(steps=steps)
        mean = inverse_transform(
            forecast_result.predicted_mean,
            fitted.transform,
        )
        forecast_path = pd.DatetimeIndex(
            forecast_result.predicted_mean.index
        )
        monthly = pd.DataFrame(
            {
                "month": forecast_path.to_period("M").astype(str),
                "month_timestamp": forecast_path,
                "forecast_daily_average_requests": np.clip(
                    mean,
                    0,
                    None,
                ),
            }
        )

        for confidence_level in config.forecast_confidence_levels:
            label = int(round(confidence_level * 100))
            frame = forecast_result.summary_frame(
                alpha=1 - confidence_level
            )
            monthly[f"lower_{label}_daily_average"] = np.clip(
                inverse_transform(
                    frame["mean_ci_lower"].to_numpy(),
                    fitted.transform,
                ),
                0,
                None,
            )
            monthly[f"upper_{label}_daily_average"] = np.clip(
                inverse_transform(
                    frame["mean_ci_upper"].to_numpy(),
                    fitted.transform,
                ),
                0,
                None,
            )

        fitted_result = fitted
        diagnostics = _selected_model_diagnostics(
            fitted_result,
            window_series,
        )
    else:
        future_index = pd.date_range(
            window_series.index[-1] + pd.offsets.MonthBegin(1),
            periods=steps,
            freq="MS",
        )

        if selected["model_name"] == "seasonal_naive":
            values = _seasonal_naive_future(
                window_series,
                future_index,
            )
        else:
            values = _same_month_mean_future(
                window_series,
                future_index,
            )

        monthly = pd.DataFrame(
            {
                "month": future_index.to_period("M").astype(str),
                "month_timestamp": future_index,
                "forecast_daily_average_requests": values,
            }
        )
        diagnostics = {
            "selected_model_is_sarima": False,
            "note": (
                "SARIMA did not beat the selected baseline; "
                "prediction intervals are unavailable."
            ),
        }

    monthly["days_in_month"] = monthly["month_timestamp"].dt.days_in_month
    monthly["forecast_requests"] = (
        monthly["forecast_daily_average_requests"]
        * monthly["days_in_month"]
    )

    for confidence_level in config.forecast_confidence_levels:
        label = int(round(confidence_level * 100))
        lower_column = f"lower_{label}_daily_average"
        upper_column = f"upper_{label}_daily_average"

        if lower_column in monthly:
            monthly[f"lower_{label}_requests"] = (
                monthly[lower_column] * monthly["days_in_month"]
            )
            monthly[f"upper_{label}_requests"] = (
                monthly[upper_column] * monthly["days_in_month"]
            )

    target_rows = monthly.loc[
        monthly["month_timestamp"].dt.year == target_year
    ].copy()

    if len(target_rows) != 12:
        raise RuntimeError(
            "Forecast does not contain all twelve target-year months"
        )

    annual_row = {
        "target_year": target_year,
        "months_forecast": len(target_rows),
        "forecast_requests": float(
            target_rows["forecast_requests"].sum()
        ),
        "forecast_average_daily_requests": float(
            target_rows["forecast_daily_average_requests"].mean()
        ),
        "peak_forecast_month": target_rows.loc[
            target_rows["forecast_requests"].idxmax(),
            "month",
        ],
        "lowest_forecast_month": target_rows.loc[
            target_rows["forecast_requests"].idxmin(),
            "month",
        ],
        "interval_method": "sum_of_monthly_intervals_approximation",
    }

    for confidence_level in config.forecast_confidence_levels:
        label = int(round(confidence_level * 100))
        lower_column = f"lower_{label}_requests"
        upper_column = f"upper_{label}_requests"

        if lower_column in target_rows:
            annual_row[f"lower_{label}_requests"] = float(
                target_rows[lower_column].sum()
            )
            annual_row[f"upper_{label}_requests"] = float(
                target_rows[upper_column].sum()
            )

    annual = pd.DataFrame([annual_row])

    return monthly, annual, diagnostics


def _seasonal_naive_future(
    history: pd.Series,
    future_index: pd.DatetimeIndex,
) -> np.ndarray:

    values = []

    for month in future_index.month:
        candidates = history.loc[history.index.month == month]

        if candidates.empty:
            candidates = history

        values.append(float(candidates.iloc[-1]))

    return np.asarray(values, dtype=float)


def _same_month_mean_future(
    history: pd.Series,
    future_index: pd.DatetimeIndex,
) -> np.ndarray:

    values = []

    for month in future_index.month:
        candidates = history.loc[history.index.month == month]
        values.append(
            float(candidates.mean())
            if not candidates.empty
            else float(history.mean())
        )

    return np.asarray(values, dtype=float)


def _selected_model_diagnostics(
    fitted: FittedModel,
    training: pd.Series,
) -> dict[str, Any]:

    residuals = pd.Series(fitted.result.resid).dropna()
    information = _model_information(fitted, len(training))
    diagnostics = {
        "selected_model_is_sarima": True,
        "model_name": fitted.model_name,
        "transform": fitted.transform,
        "order": list(fitted.order),
        "seasonal_order": list(fitted.seasonal_order),
        "fit_seconds": fitted.fit_seconds,
        "residual_mean": float(residuals.mean()),
        "residual_std": float(residuals.std()),
        **information,
    }

    try:
        from statsmodels.stats.diagnostic import acorr_ljungbox

        ljung_box = acorr_ljungbox(
            residuals,
            lags=[12],
            return_df=True,
        )
        diagnostics["ljung_box_lag"] = 12
        diagnostics["ljung_box_statistic"] = float(
            ljung_box["lb_stat"].iloc[0]
        )
        diagnostics["ljung_box_pvalue"] = float(
            ljung_box["lb_pvalue"].iloc[0]
        )
    except Exception as exc:
        diagnostics["ljung_box_error"] = str(exc)

    return diagnostics
