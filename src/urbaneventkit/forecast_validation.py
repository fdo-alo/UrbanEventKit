"""Frozen-grid prospective scoring and replay of the production forecaster."""
from __future__ import annotations

import json
import numpy as np
import pandas as pd
import geopandas as gpd
from sklearn.metrics import mean_absolute_error, mean_poisson_deviance

from urbaneventkit.date_boundaries import cutoff_end_exclusive
from urbaneventkit.forecasting import build_forecast, positive_integer
from urbaneventkit.modeling import add_future_event_count, evaluate_top_k_capture, temporal_target_end
from urbaneventkit.export import save_csv
from urbaneventkit.manifests import atomic_json, identity
from urbaneventkit.pipeline_config import load_city_config, get_pipeline_path


def selected_forecast_path(config, options=None):
    import re
    settings = {**config.get("pipeline", {}), **(options or {})}
    run_id = settings.get("forecast_validation_run_id")
    if not run_id:
        return get_pipeline_path(config, "forecast_gpkg")
    if not isinstance(run_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", run_id):
        raise ValueError("Invalid forecast run identifier.")
    return get_pipeline_path(config, "forecast_report").parent / "forecast_history" / run_id / "forecast.gpkg"


def score_forecast(grid, events, observed_through, event_date_column="event_date"):
    """Score [start,end) on the saved geometries; require explicit coverage.

    observed_through is a reviewed inclusive complete date, not inferred from
    the most recent incident. Reports count out-of-grid records separately.
    """
    if grid.empty or grid.grid_id.duplicated().any():
        raise ValueError("Forecast must contain unique grid cells.")
    starts = pd.to_datetime(grid.forecast_start).unique()
    ends = pd.to_datetime(grid.forecast_end_exclusive).unique()
    if len(starts) != 1 or len(ends) != 1:
        raise ValueError("Select exactly one forecast window.")
    start, end = pd.Timestamp(starts[0]), pd.Timestamp(ends[0])
    if start >= end:
        raise ValueError("Forecast window is invalid.")
    if observed_through is None or cutoff_end_exclusive(observed_through) < end:
        return {"status": "pending", "forecast_start": str(start), "forecast_end_exclusive": str(end),
                "reason": "Complete observed coverage through the forecast end has not been confirmed."}, grid.copy()
    dates = pd.to_datetime(events[event_date_column], errors="coerce")
    future = events.loc[(dates >= start) & (dates < end)].copy()
    scored = add_future_event_count(grid.drop(columns="future_event_count", errors="ignore"), future)
    scored = scored.sort_values("grid_id", kind="stable")
    metrics = []
    groups = [("all_cells", scored)]
    if "city_coverage_fraction" in scored:
        groups.append(("coverage_at_least_1pct", scored.loc[scored.city_coverage_fraction >= .01]))
    for scope, frame in groups:
        if frame.empty:
            continue
        actual = frame.future_event_count
        for method, column in (("forecast", "estimated_event_count"), ("heuristic", "priority_score_baseline"),
                                ("historical_frequency", "event_count"), ("recent_frequency", "event_count_1y")):
            if column not in frame:
                continue
            scores = frame[column].to_numpy(dtype=float)
            if not np.isfinite(scores).all() or (scores < 0).any():
                raise ValueError(f"Invalid nonnegative scores for {method}.")
            ranking = evaluate_top_k_capture(frame, column)
            for row in ranking.to_dict("records"):
                if actual.sum() == 0:
                    row.update(capture_rate=None, lift_over_random=None)
                row.update(scope=scope, method=method, cells=len(frame),
                           mae=float(mean_absolute_error(actual, scores)) if method == "forecast" else None,
                           poisson_deviance=float(mean_poisson_deviance(actual, np.maximum(scores, 1e-12))) if method == "forecast" else None)
                metrics.append(row)
    corr = (scored.estimated_event_count.rank().corr(scored.priority_score_baseline.rank())
            if scored.estimated_event_count.nunique() > 1 and scored.priority_score_baseline.nunique() > 1 else None)
    return {"status": "evaluated", "forecast_start": str(start), "forecast_end_exclusive": str(end),
            "observed_through": str(observed_through), "events_in_window": len(future),
            "events_in_grid": int(scored.future_event_count.sum()),
            "events_outside_grid": len(future) - int(scored.future_event_count.sum()),
            "spearman_vs_heuristic": float(corr) if pd.notna(corr) else None,
            "metrics": metrics,
            "interpretation": "Count errors apply to the forecast only. Heuristic and raw frequencies are ranking benchmarks, not count estimates. Zero-event capture is undefined. Small-cell sensitivity reranks the retained subset."}, scored


def run_forecast_validation(config_path, options=None):
    from urbaneventkit.pipelines.spatial_events import load_city_boundary, load_role_layers
    config = load_city_config(config_path)
    pipeline = {**config.get("pipeline", {}), **(options or {})}
    events, _ = load_role_layers(config, get_pipeline_path(config, "intermediate_gpkg"), "events")
    assets, _ = load_role_layers(config, get_pipeline_path(config, "intermediate_gpkg"), "assets", required=False)
    date_column = pipeline.get("event_date_column", "event_date")
    dates = pd.to_datetime(events[date_column], errors="coerce")
    grid_path = selected_forecast_path(config, options)
    frozen = gpd.read_file(grid_path, layer="forecast")
    prospective, scored = score_forecast(frozen, events, pipeline.get("forecast_observed_through"), date_column)
    prospective.update(run_id=str(frozen.run_id.iloc[0]), artifact_identity=identity(grid_path))
    rows = []
    if prospective["status"] == "evaluated":
        rows.extend({**m, "evaluation": "published_forecast", "cutoff_date": str(frozen.cutoff_date.iloc[0])}
                    for m in prospective["metrics"])
    horizon = positive_integer(pipeline.get("forecast_horizon_months", 1), "forecast_horizon_months")
    count = positive_integer(pipeline.get("forecast_backtest_count", 3), "forecast_backtest_count")
    coverage = pd.Timestamp(pipeline.get("forecast_observed_through", dates.max().normalize()))
    candidates = pd.date_range(dates.min().normalize() + pd.DateOffset(months=positive_integer(pipeline.get("forecast_history_months",12), "forecast_history_months") + horizon + 1),
                               min(coverage, dates.max().normalize()), freq=pd.offsets.MonthEnd())
    cutoffs = pipeline.get("forecast_backtest_cutoffs")
    if cutoffs is None:
        cutoffs = [c for c in candidates if cutoff_end_exclusive(temporal_target_end(c, horizon)) <= cutoff_end_exclusive(coverage)][-count:]
    replays = []
    boundary = load_city_boundary(config)
    for value in cutoffs:
        cutoff = pd.Timestamp(value).normalize()
        if cutoff_end_exclusive(temporal_target_end(cutoff, horizon)) > cutoff_end_exclusive(coverage):
            raise ValueError("Backtest target exceeds observed coverage.")
        historical = events.loc[dates < cutoff_end_exclusive(cutoff)].copy()
        replay, training = build_forecast(historical, assets, boundary, config["analysis_crs"], cutoff_date=cutoff,
            horizon_months=horizon, history_months=pipeline.get("forecast_history_months",12),
            max_train_cutoffs=pipeline.get("forecast_max_train_cutoffs",24),
            event_date_column=date_column, cell_size=pipeline.get("cell_size",500))
        result, _ = score_forecast(replay, events, coverage, date_column)
        result.update(cutoff_date=str(cutoff), last_train_target_end=training["last_train_target_end"])
        replays.append(result)
        rows.extend({**m, "evaluation": "retrospective_replay", "cutoff_date": str(cutoff)} for m in result["metrics"])
    columns = ["evaluation", "cutoff_date", "scope", "method", "cells", "mae", "poisson_deviance",
               "top_fraction", "top_n_cells", "captured_future_events", "total_future_events", "capture_rate", "lift_over_random"]
    save_csv(pd.DataFrame(rows, columns=columns), get_pipeline_path(config,"forecast_validation_csv"), index=False)
    retrospective = pd.DataFrame([row for row in rows if row["evaluation"] == "retrospective_replay"])
    summary = []
    if not retrospective.empty:
        for (scope, method, fraction), group in retrospective.groupby(["scope", "method", "top_fraction"]):
            def mean_or_none(column):
                values = pd.to_numeric(group[column], errors="coerce").dropna()
                return float(values.mean()) if len(values) else None
            summary.append({"scope":scope, "method":method, "top_fraction":float(fraction),
                            "windows":len(group), "capture_windows":int(group.capture_rate.notna().sum()),
                            "mean_capture_rate":mean_or_none("capture_rate"),
                            "mean_mae":mean_or_none("mae"), "mean_poisson_deviance":mean_or_none("poisson_deviance")})
        for row in summary:
            baseline = next(item for item in summary if item["scope"] == row["scope"] and item["method"] == "heuristic" and item["top_fraction"] == row["top_fraction"])
            row["capture_difference_vs_heuristic"] = (row["mean_capture_rate"] - baseline["mean_capture_rate"]
                if row["mean_capture_rate"] is not None and baseline["mean_capture_rate"] is not None else None)
    report = {"prospective": prospective, "backtests": replays, "backtest_summary": summary,
              "aggregation": "Equal weight per cutoff; windows without events excluded from capture means. Count errors reported only for count forecasts.",
              "coverage_basis": "reviewed forecast_observed_through" if pipeline.get("forecast_observed_through") else
                                "Backtests use latest event as conservative availability bound; source completeness is unverified.",
              "forecast_artifact": identity(grid_path)}
    atomic_json(get_pipeline_path(config,"forecast_validation_report"),report)
