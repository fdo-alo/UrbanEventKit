"""Prospective count forecasts, using only completed historical target windows."""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import numpy as np
import pandas as pd
from sklearn.dummy import DummyRegressor

from urbaneventkit.date_boundaries import cutoff_end_exclusive, cutoff_reference_time
from urbaneventkit.export import save_csv, save_gpkg
from urbaneventkit.features import build_grid_features
from urbaneventkit.grid import build_event_grid
from urbaneventkit.manifests import atomic_json
from urbaneventkit.modeling import (
    build_supervised_grid_table, get_available_feature_columns,
    temporal_target_end, train_hist_poisson_regressor,
)
from urbaneventkit.pipeline_config import get_pipeline_path, load_city_config


def positive_integer(value, name):
    try:
        number = int(value)
        valid = not isinstance(value, bool) and number > 0 and float(value) == number
    except (ValueError, TypeError, OverflowError):
        valid = False
    if not valid:
        raise ValueError(f"{name} must be a positive integer.")
    return number


def build_forecast(events, assets, boundary, analysis_crs, *, horizon_months=1,
                   cell_size=500, event_date_column="event_date", history_months=12,
                   max_train_cutoffs=24, cutoff_date=None):
    """Fit on mature monthly labels; infer at the latest observed calendar day.

    Source completeness is unknown: the latest observed day is an information
    cutoff, never an assertion that the source covers the full calendar month.
    Assets are treated as a static inventory at all historical cutoffs.
    """
    horizon = positive_integer(horizon_months, "forecast_horizon_months")
    history = positive_integer(history_months, "forecast_history_months")
    limit = positive_integer(max_train_cutoffs, "forecast_max_train_cutoffs")
    events = events.copy()
    events[event_date_column] = pd.to_datetime(events[event_date_column], errors="coerce")
    events = events.loc[events[event_date_column].notna()].copy()
    if events.empty:
        raise ValueError("Forecast requires valid dated events.")
    dates = events[event_date_column]
    cutoff = dates.max().normalize() if cutoff_date is None else pd.Timestamp(cutoff_date).normalize()
    if dates.max() >= cutoff_end_exclusive(cutoff):
        raise ValueError("Forecast inputs contain events after the information cutoff.")
    first = dates.min().normalize() + pd.DateOffset(months=history) + pd.offsets.MonthEnd(0)
    cutoffs = [c for c in pd.date_range(first, cutoff, freq=pd.offsets.MonthEnd())
               if cutoff_end_exclusive(temporal_target_end(c, horizon)) <= cutoff_end_exclusive(cutoff)]
    cutoffs = cutoffs[-limit:]
    if not cutoffs:
        raise ValueError("Insufficient history for a completed forecast training window; "
                         "add data or review forecast_history_months and forecast_horizon_months.")
    training = build_supervised_grid_table(
        events, assets, boundary, analysis_crs, cutoffs,
        event_date_column=event_date_column, cell_size=cell_size, future_window_months=horizon,
    )
    # Inference has no target columns and never needs future observations.
    grid = build_event_grid(events=events, assets=assets, boundary=boundary,
                           analysis_crs=analysis_crs, cell_size=cell_size)
    grid = build_grid_features(grid, events, event_date_column=event_date_column,
                               reference_date=cutoff_reference_time(cutoff))
    columns = get_available_feature_columns(training)
    # Preserve seasonality without requiring unknown future weather observations.
    for frame, months in ((training, pd.to_datetime(training.cutoff_date).dt.month),
                          (grid, cutoff.month)):
        frame["cutoff_month_sin"] = np.sin(2 * np.pi * months / 12)
        frame["cutoff_month_cos"] = np.cos(2 * np.pi * months / 12)
    columns += ["cutoff_month_sin", "cutoff_month_cos"]
    target = training.future_event_count
    model = train_hist_poisson_regressor() if target.sum() > 0 else DummyRegressor(strategy="constant", constant=0)
    model.fit(training[columns], target)
    predicted = np.clip(model.predict(grid[columns]), 0, None)
    if not np.isfinite(predicted).all():
        raise ValueError("Forecast produced non-finite estimates.")
    grid["estimated_event_count"] = predicted
    grid["priority_rank"] = grid.estimated_event_count.rank(method="first", ascending=False).astype(int)
    grid["priority_fraction"] = grid.priority_rank / len(grid)
    grid["cutoff_date"] = cutoff
    grid["forecast_start"] = cutoff_end_exclusive(cutoff)
    grid["forecast_end_exclusive"] = cutoff_end_exclusive(temporal_target_end(cutoff, horizon))
    grid["horizon_months"] = horizon
    grid["prediction_kind"] = "estimated_event_count"
    grid["model"] = "hist_poisson" if target.sum() > 0 else "constant_zero"
    grid["small_coverage_cell"] = grid.city_coverage_fraction < 0.01
    tiny = grid.loc[grid.small_coverage_cell]
    correlation = (grid.estimated_event_count.rank().corr(grid.priority_score_baseline.rank())
                   if grid.estimated_event_count.nunique() > 1 and grid.priority_score_baseline.nunique() > 1 else None)
    report = {
        "observed_start": str(dates.min()), "observed_end": str(dates.max()),
        "cutoff_date": str(cutoff), "forecast_start": str(grid.forecast_start.iloc[0]),
        "forecast_end_exclusive": str(grid.forecast_end_exclusive.iloc[0]),
        "horizon_months": horizon, "training_cutoffs": [str(c) for c in cutoffs],
        "last_train_target_end": str(training.future_window_end.max()),
        "training_rows": len(training), "features": columns, "model": grid.model.iloc[0],
        "feature_profile": "event_only" if assets is None else "events_and_assets",
        "spearman_vs_heuristic": float(correlation) if pd.notna(correlation) else None,
        "small_cell_diagnostics": {"coverage_threshold": 0.01, "cells": len(tiny),
                                   "minimum_area_sq_km": float(grid.area_sq_km.min()),
                                   "estimated_count_in_small_cells": float(tiny.estimated_event_count.sum()),
                                   "maximum_event_density": float(grid.event_density.max()),
                                   "maximum_small_cell_event_density": float(tiny.event_density.max()) if len(tiny) else None,
                                   "policy": "Retained; evaluate sensitivity on cells with at least 1% city coverage."},
        "interpretation": "Estimated counts, not calibrated probabilities. No future labels used in inference. "
                          "Latest event date does not prove source completeness. Assets assumed static. "
                          "Forecast starts after the observed day; it is not anchored to today's date.",
    }
    return grid.sort_values("priority_rank"), report


def run_forecast(config_path, options=None):
    from urbaneventkit.pipelines.spatial_events import load_city_boundary, load_role_layers
    from urbaneventkit.validation import validate_city_config
    config = load_city_config(config_path)
    validate_city_config(config)
    pipeline = config.get("pipeline", {})
    intermediate = get_pipeline_path(config, "intermediate_gpkg")
    events, _ = load_role_layers(config, intermediate, "events")
    assets, _ = load_role_layers(config, intermediate, "assets", required=False)
    settings = {**pipeline, **(options or {})}
    grid, report = build_forecast(
        events, assets, load_city_boundary(config), config["analysis_crs"],
        horizon_months=settings.get("forecast_horizon_months", 1),
        history_months=settings.get("forecast_history_months", 12),
        max_train_cutoffs=settings.get("forecast_max_train_cutoffs", 24),
        cell_size=pipeline.get("cell_size", 500),
        event_date_column=pipeline.get("event_date_column", "event_date"),
    )
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + "_" + uuid4().hex[:8]
    report.update(run_id=run_id, generated_at=datetime.now(timezone.utc).isoformat())
    grid["run_id"] = run_id
    csv = get_pipeline_path(config, "forecast_csv")
    gpkg = get_pipeline_path(config, "forecast_gpkg")
    report_path = get_pipeline_path(config, "forecast_report")
    # Versioned files preserve each forecast for later validation against arrivals.
    archive = report_path.parent / "forecast_history" / run_id
    save_csv(grid.drop(columns="geometry"), archive / "forecast.csv", index=False)
    save_gpkg(grid, archive / "forecast.gpkg", "forecast")
    atomic_json(archive / "report.json", report)
    save_csv(grid.drop(columns="geometry"), csv, index=False)
    save_gpkg(grid, gpkg, "forecast")
    atomic_json(report_path, report)
    print(f"Forecast {run_id}: {report['forecast_start']} to {report['forecast_end_exclusive']} (exclusive)")
