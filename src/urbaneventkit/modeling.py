from __future__ import annotations

import geopandas as gpd
import numpy as np
import pandas as pd

from urbaneventkit.date_boundaries import cutoff_end_exclusive, cutoff_reference_time
from urbaneventkit.features import build_grid_features
from urbaneventkit.grid import build_event_grid

from sklearn.ensemble import (
    GradientBoostingClassifier,
    HistGradientBoostingClassifier,
    HistGradientBoostingRegressor,
    RandomForestClassifier,
    RandomForestRegressor,
)

from sklearn.linear_model import (
    LogisticRegression,
    PoissonRegressor,
    TweedieRegressor,
)

from sklearn.metrics import (
    average_precision_score,
    mean_absolute_error,
    mean_poisson_deviance,
    roc_auc_score,
)


from sklearn.impute import SimpleImputer
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

DEFAULT_ML_FEATURE_COLUMNS = [
    "event_count",
    "event_count_1y",
    "event_count_3y",
    "event_count_5y",
    "event_density",
    "asset_count",
    "asset_density",
    "event_per_asset",
    "days_since_last_event",
    "days_per_recent_event_1y",
    "days_per_recent_event_3y",
]


def temporal_target_end(
    cutoff_date: str | pd.Timestamp,
    horizon_months: int,
) -> pd.Timestamp:
    """Resolve a forecast target end while preserving month-end semantics."""
    if int(horizon_months) != float(horizon_months) or int(horizon_months) <= 0:
        raise ValueError("horizon_months must be a positive integer.")
    cutoff = pd.Timestamp(cutoff_date)
    target_end = cutoff + pd.DateOffset(months=int(horizon_months))
    if cutoff.is_month_end:
        target_end = target_end + pd.offsets.MonthEnd(0)
    return target_end






def split_events_by_date(
    events: gpd.GeoDataFrame,
    event_date_column: str,
    cutoff_date: str | pd.Timestamp,
    future_window_months: int | None = None,
) -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame]:
    """Split at full-day cutoffs using non-overlapping [start, end) windows.

    Midnight cutoffs represent the complete date. Explicit intraday cutoffs
    retain instant semantics. Target end dates follow the same convention.
    """
    if event_date_column not in events.columns:
        raise ValueError(f"Missing event date column: {event_date_column}")

    events = events.copy()
    events[event_date_column] = pd.to_datetime(
        events[event_date_column],
        errors="coerce",
    )

    cutoff_date = pd.Timestamp(cutoff_date)

    valid_events = events.loc[
        events[event_date_column].notna()
    ].copy()

    start_exclusive = cutoff_end_exclusive(cutoff_date)
    historical_events = valid_events.loc[
        valid_events[event_date_column] < start_exclusive
    ].copy()

    if future_window_months is None:
        future_events = valid_events.loc[
            valid_events[event_date_column] >= start_exclusive
        ].copy()
    else:
        future_end_date = temporal_target_end(cutoff_date, future_window_months)

        future_events = valid_events.loc[
            (valid_events[event_date_column] >= start_exclusive)
            & (valid_events[event_date_column] < cutoff_end_exclusive(future_end_date))
        ].copy()

    return historical_events, future_events


def add_future_event_count(
    grid: gpd.GeoDataFrame,
    future_events: gpd.GeoDataFrame,
    output_column: str = "future_event_count",
) -> gpd.GeoDataFrame:
    """
    Count future events inside each grid cell.
    """
    grid = grid.copy()

    if grid.crs is None:
        raise ValueError("Grid must have a CRS.")

    if future_events.crs is None:
        raise ValueError("Future events must have a CRS.")

    if future_events.crs != grid.crs:
        future_events = future_events.to_crs(grid.crs)

    if future_events.empty:
        grid[output_column] = 0
        return grid

    joined = gpd.sjoin(
        future_events[["geometry"]],
        grid[["grid_id", "geometry"]],
        how="left",
        predicate="within",
    )

    counts = (
        joined.groupby("grid_id")
        .size()
        .rename(output_column)
        .reset_index()
    )

    grid = grid.merge(counts, on="grid_id", how="left")
    grid[output_column] = grid[output_column].fillna(0).astype(int)

    return grid


def evaluate_top_k_capture(
    grid: gpd.GeoDataFrame,
    score_column: str = "priority_score_baseline",
    future_count_column: str = "future_event_count",
    top_fractions: list[float] | None = None,
) -> pd.DataFrame:
    """
    Evaluate how many future events are captured by the top-ranked grid cells.

    Example:
    top 10% cells capture 35% of future events.
    """
    if top_fractions is None:
        top_fractions = [0.05, 0.10, 0.20, 0.30]

    if score_column not in grid.columns:
        raise ValueError(f"Missing score column: {score_column}")

    if future_count_column not in grid.columns:
        raise ValueError(f"Missing future count column: {future_count_column}")

    total_future_events = int(grid[future_count_column].sum())
    total_cells = len(grid)

    rows = []

    ranked_grid = grid.sort_values(
        score_column,
        ascending=False,
        kind="stable",
    ).copy()

    for fraction in top_fractions:
        top_n = max(1, int(np.ceil(total_cells * fraction)))

        top_grid = ranked_grid.head(top_n)
        captured_events = int(top_grid[future_count_column].sum())

        if total_future_events == 0:
            capture_rate = 0.0
        else:
            capture_rate = captured_events / total_future_events

        lift = capture_rate / fraction if fraction > 0 else 0.0

        rows.append(
            {
                "top_fraction": fraction,
                "top_n_cells": top_n,
                "captured_future_events": captured_events,
                "total_future_events": total_future_events,
                "capture_rate": capture_rate,
                "lift_over_random": lift,
            }
        )

    return pd.DataFrame(rows)


def evaluate_baseline_temporal_split(
    events: gpd.GeoDataFrame,
    assets: gpd.GeoDataFrame | None,
    boundary: gpd.GeoDataFrame,
    analysis_crs: str,
    cutoff_date: str | pd.Timestamp,
    event_date_column: str = "event_date",
    cell_size: float = 500,
    future_window_months: int | None = 12,
) -> tuple[gpd.GeoDataFrame, pd.DataFrame]:
    """
    Build a baseline event grid using events up to cutoff_date and evaluate
    whether high-score cells capture future events after cutoff_date.

    If future_window_months is provided, future events are limited to a fixed
    horizon after the cutoff date.
    """
    historical_events, future_events = split_events_by_date(
        events=events,
        event_date_column=event_date_column,
        cutoff_date=cutoff_date,
        future_window_months=future_window_months,
    )

    print("\nTemporal modeling split")
    print(f"Cutoff date: {pd.Timestamp(cutoff_date)}")
    print(f"Future window months: {future_window_months}")
    print(f"Historical events: {len(historical_events):,}")
    print(f"Future events: {len(future_events):,}")

    event_grid = build_event_grid(
        events=historical_events,
        assets=assets,
        boundary=boundary,
        analysis_crs=analysis_crs,
        cell_size=cell_size,
    )

    event_grid = build_grid_features(
        grid=event_grid,
        events=historical_events,
        event_date_column=event_date_column,
        reference_date=cutoff_reference_time(cutoff_date),
    )

    event_grid = add_future_event_count(
        grid=event_grid,
        future_events=future_events,
        output_column="future_event_count",
    )

    evaluation = evaluate_prioritization_benchmarks(event_grid)
    evaluation["target_source_event_count"] = len(future_events)
    evaluation["target_spatially_assigned_event_count"] = int(event_grid["future_event_count"].sum())
    evaluation["target_unassigned_event_count"] = len(future_events) - int(event_grid["future_event_count"].sum())

    return event_grid, evaluation

def evaluate_baseline_multiple_cutoffs(
    events: gpd.GeoDataFrame,
    assets: gpd.GeoDataFrame | None,
    boundary: gpd.GeoDataFrame,
    analysis_crs: str,
    cutoff_dates: list[str | pd.Timestamp],
    event_date_column: str = "event_date",
    cell_size: float = 500,
    future_window_months: int | None = None,
) -> pd.DataFrame:
    """
    Evaluate the baseline priority score across multiple temporal cutoffs.
    """
    rows = []

    for cutoff_date in cutoff_dates:
        _, evaluation = evaluate_baseline_temporal_split(
            events=events,
            assets=assets,
            boundary=boundary,
            analysis_crs=analysis_crs,
            cutoff_date=cutoff_date,
            event_date_column=event_date_column,
            cell_size=cell_size,
            future_window_months=future_window_months,
        )

        evaluation = evaluation.copy()
        evaluation["cutoff_date"] = pd.Timestamp(cutoff_date)
        evaluation["future_window_months"] = future_window_months

        rows.append(evaluation)

    if not rows:
        return pd.DataFrame()

    return pd.concat(rows, ignore_index=True)


def build_temporal_cutoffs(
    start_date: str | pd.Timestamp,
    end_date: str | pd.Timestamp,
    frequency: str = "monthly",
) -> list[pd.Timestamp]:
    """Build normalized period-end cutoffs for temporal backtests."""
    frequency_aliases = {
        "monthly": "ME",
        "month": "ME",
        "quarterly": "QE",
        "quarter": "QE",
        "annual": "YE",
        "yearly": "YE",
        "year": "YE",
    }
    normalized_frequency = str(frequency).strip().lower()
    try:
        pandas_frequency = frequency_aliases[normalized_frequency]
    except KeyError as exc:
        raise ValueError(
            "cutoff_frequency must be monthly, quarterly, or annual."
        ) from exc

    start = pd.Timestamp(start_date)
    end = pd.Timestamp(end_date)
    if start > end:
        raise ValueError("cutoff_start must be on or before cutoff_end.")

    return list(pd.date_range(start=start, end=end, freq=pandas_frequency))


def build_valid_backtest_scenarios(
    events: gpd.GeoDataFrame,
    event_date_column: str,
    cutoff_dates: list[str | pd.Timestamp],
    horizons_months: list[int],
) -> pd.DataFrame:
    """
    Return cutoff/horizon combinations whose complete target window is observed.

    A scenario is valid only when events cover both the cutoff and the full
    future horizon. This prevents absent future months from being interpreted
    as zero incidents.
    """
    if event_date_column not in events.columns:
        raise ValueError(f"Missing event date column: {event_date_column}")

    event_dates = pd.to_datetime(events[event_date_column], errors="coerce").dropna()
    if event_dates.empty:
        raise ValueError("No valid event dates are available for temporal backtests.")

    normalized_horizons = sorted({int(value) for value in horizons_months})
    if not normalized_horizons or any(value <= 0 for value in normalized_horizons):
        raise ValueError("horizons_months must contain positive integers.")

    coverage_start = event_dates.min().normalize()
    coverage_end = event_dates.max().normalize()
    rows = []
    for cutoff_value in sorted({pd.Timestamp(value) for value in cutoff_dates}):
        cutoff = cutoff_value.normalize()
        if cutoff < coverage_start or cutoff > coverage_end:
            continue
        for horizon in normalized_horizons:
            target_end = temporal_target_end(cutoff, horizon)
            if target_end > coverage_end:
                continue
            rows.append(
                {
                    "cutoff_date": cutoff,
                    "horizon_months": horizon,
                    "target_start_date": cutoff_end_exclusive(cutoff),
                    "target_end_exclusive": cutoff_end_exclusive(target_end),
                    "interval_convention": "[target_start_date, target_end_exclusive)",
                    "target_end_date": target_end,
                    "event_coverage_start": coverage_start,
                    "event_coverage_end": coverage_end,
                }
            )

    return pd.DataFrame(
        rows,
        columns=[
            "cutoff_date",
            "horizon_months",
            "target_start_date",
            "target_end_exclusive",
            "interval_convention",
            "target_end_date",
            "event_coverage_start",
            "event_coverage_end",
        ],
    )

def build_supervised_grid_table_for_cutoff(
    events: gpd.GeoDataFrame,
    assets: gpd.GeoDataFrame | None,
    boundary: gpd.GeoDataFrame,
    analysis_crs: str,
    cutoff_date: str | pd.Timestamp,
    event_date_column: str = "event_date",
    cell_size: float = 500,
    future_window_months: int = 12,
) -> gpd.GeoDataFrame:
    """
    Build a supervised grid-level table for one temporal cutoff.

    Historical events up to cutoff_date are used to build features.
    Future events within a fixed window after cutoff_date are used to create
    the target.
    """
    cutoff_date = pd.Timestamp(cutoff_date)

    historical_events, future_events = split_events_by_date(
        events=events,
        event_date_column=event_date_column,
        cutoff_date=cutoff_date,
        future_window_months=future_window_months,
    )

    event_grid = build_event_grid(
        events=historical_events,
        assets=assets,
        boundary=boundary,
        analysis_crs=analysis_crs,
        cell_size=cell_size,
    )

    event_grid = build_grid_features(
        grid=event_grid,
        events=historical_events,
        event_date_column=event_date_column,
        reference_date=cutoff_reference_time(cutoff_date),
    )

    event_grid = add_future_event_count(
        grid=event_grid,
        future_events=future_events,
        output_column="future_event_count",
    )

    event_grid["future_event_flag"] = (
        event_grid["future_event_count"] > 0
    ).astype(int)

    event_grid["cutoff_date"] = cutoff_date
    event_grid["future_window_end"] = temporal_target_end(cutoff_date, future_window_months)
    event_grid["future_window_end_exclusive"] = cutoff_end_exclusive(temporal_target_end(cutoff_date, future_window_months))
    event_grid["future_window_months"] = future_window_months
    event_grid["historical_event_count_total"] = len(historical_events)
    event_grid["future_event_count_total"] = len(future_events)
    future_hotspot_threshold = ml_high_event_threshold(
        event_grid,
        count_column="future_event_count",
        quantile=0.80,
    )

    event_grid["future_high_event_flag"] = (
            event_grid["future_event_count"] >= future_hotspot_threshold
    ).astype(int)

    event_grid["future_hotspot_threshold"] = float(future_hotspot_threshold)
    event_grid["feature_profile"] = (
        "events_and_assets" if assets is not None else "event_only"
    )

    return event_grid

def build_supervised_grid_table(
    events: gpd.GeoDataFrame,
    assets: gpd.GeoDataFrame | None,
    boundary: gpd.GeoDataFrame,
    analysis_crs: str,
    cutoff_dates: list[str | pd.Timestamp],
    event_date_column: str = "event_date",
    cell_size: float = 500,
    future_window_months: int = 12,
) -> gpd.GeoDataFrame:
    """
    Build a supervised grid-level table across multiple temporal cutoffs.
    """
    rows = []

    for cutoff_date in cutoff_dates:
        print(f"\nBuilding supervised table for cutoff: {cutoff_date}")
        print(f"Future window months: {future_window_months}")

        supervised_grid = build_supervised_grid_table_for_cutoff(
            events=events,
            assets=assets,
            boundary=boundary,
            analysis_crs=analysis_crs,
            cutoff_date=cutoff_date,
            event_date_column=event_date_column,
            cell_size=cell_size,
            future_window_months=future_window_months,
        )

        rows.append(supervised_grid)

    if not rows:
        raise ValueError("No cutoff dates were provided.")

    supervised_table = pd.concat(rows, ignore_index=True)

    supervised_table = gpd.GeoDataFrame(
        supervised_table,
        geometry="geometry",
        crs=analysis_crs,
    )

    return supervised_table

def make_ml_table(
    supervised_grid: gpd.GeoDataFrame,
    drop_geometry: bool = True,
) -> pd.DataFrame:
    """
    Convert the supervised GeoDataFrame into a tabular ML-ready DataFrame.
    """
    ml_table = supervised_grid.copy()

    if drop_geometry and "geometry" in ml_table.columns:
        ml_table = pd.DataFrame(ml_table.drop(columns="geometry"))

    # Convert timestamps to string/date-friendly columns for CSV compatibility.
    if "cutoff_date" in ml_table.columns:
        ml_table["cutoff_date"] = pd.to_datetime(
            ml_table["cutoff_date"],
            errors="coerce",
        )

    if "last_event_date" in ml_table.columns:
        ml_table["last_event_date"] = pd.to_datetime(
            ml_table["last_event_date"],
            errors="coerce",
        )

    return ml_table

def ml_high_event_threshold(
    grid: gpd.GeoDataFrame,
    count_column: str = "future_event_count",
    quantile: float = 0.80,
) -> float:
    """
    Define a high-future-event threshold using positive future counts.

    Uses the 80th percentile of non-zero future event counts by default.
    """
    if count_column not in grid.columns:
        raise ValueError(f"Missing count column: {count_column}")

    positive_counts = grid.loc[
        grid[count_column] > 0,
        count_column,
    ]

    if positive_counts.empty:
        return 1.0

    threshold = positive_counts.quantile(quantile)

    return max(1.0, float(threshold))

def build_temporal_ml_dataset(
    events: gpd.GeoDataFrame,
    assets: gpd.GeoDataFrame | None,
    boundary: gpd.GeoDataFrame,
    analysis_crs: str,
    cutoff_date: str | pd.Timestamp,
    event_date_column: str = "event_date",
    cell_size: float = 500,
    future_window_months: int | None = 12,
) -> gpd.GeoDataFrame:
    """
    Build a cell-level ML dataset using historical features and future outcomes.

    Features are built using events up to cutoff_date.
    Targets are built using events after cutoff_date.
    """
    historical_events, future_events = split_events_by_date(
        events=events,
        event_date_column=event_date_column,
        cutoff_date=cutoff_date,
        future_window_months=future_window_months,
    )

    print("\nTemporal ML dataset")
    print(f"Cutoff date: {pd.Timestamp(cutoff_date)}")
    print(f"Future window months: {future_window_months}")
    print(f"Historical events: {len(historical_events):,}")
    print(f"Future events: {len(future_events):,}")

    grid = build_event_grid(
        events=historical_events,
        assets=assets,
        boundary=boundary,
        analysis_crs=analysis_crs,
        cell_size=cell_size,
    )

    grid = build_grid_features(
        grid=grid,
        events=historical_events,
        event_date_column=event_date_column,
        reference_date=cutoff_reference_time(cutoff_date),
    )

    grid = add_future_event_count(
        grid=grid,
        future_events=future_events,
        output_column="future_event_count",
    )

    grid["future_event_flag"] = (
        grid["future_event_count"] > 0
    ).astype(int)

    high_event_threshold = ml_high_event_threshold(
        grid=grid,
        count_column="future_event_count",
    )

    grid["future_high_event_flag"] = (
            grid["future_event_count"] >= high_event_threshold
    ).astype(int)

    grid["future_high_event_threshold"] = high_event_threshold

    return grid

def get_available_feature_columns(
    grid: gpd.GeoDataFrame,
    feature_columns: list[str] | None = None,
) -> list[str]:
    """
    Return feature columns that exist in the grid.
    """
    if feature_columns is None:
        feature_columns = DEFAULT_ML_FEATURE_COLUMNS

    available_columns = [
        column for column in feature_columns
        if column in grid.columns
    ]

    missing_columns = [
        column for column in feature_columns
        if column not in grid.columns
    ]

    if missing_columns:
        print(f"Missing ML feature columns skipped: {missing_columns}")

    if not available_columns:
        raise ValueError("No ML feature columns are available.")

    return available_columns


def train_logistic_regression_classifier() -> Pipeline:
    """
    Create a logistic regression classifier pipeline.
    """
    return Pipeline(
        steps=[
            ("imputer", SimpleImputer(strategy="median")),
            ("scaler", StandardScaler()),
            (
                "model",
                LogisticRegression(
                    max_iter=1000,
                    class_weight="balanced",
                    random_state=123,
                    solver="liblinear",
                ),
            ),
        ]
    )


def train_random_forest_classifier() -> Pipeline:
    """
    Create a random forest classifier pipeline.
    """
    return Pipeline(
        steps=[
            ("imputer", SimpleImputer(strategy="median")),
            (
                "model",
                RandomForestClassifier(
                    n_estimators=500,
                    max_depth=4,
                    min_samples_leaf=20,
                    min_samples_split=40,
                    max_features="sqrt",
                    class_weight="balanced",
                    random_state=123,
                    n_jobs=1,
                ),
            ),
        ]
    )

def evaluate_classifier_predictions(
    grid: gpd.GeoDataFrame,
    score_column: str,
    target_column: str = "future_high_event_flag",
    future_count_column: str = "future_event_count",
) -> dict[str, float]:
    """
    Evaluate classifier predictions with ranking and classification metrics.
    """
    y_true = grid[target_column].astype(int)
    y_score = grid[score_column].astype(float)

    positive_count = int(y_true.sum())

    metrics = {
        "positive_cells": positive_count,
        "total_cells": len(grid),
    }

    if y_true.nunique() < 2:
        metrics["roc_auc"] = np.nan
        metrics["average_precision"] = np.nan
    else:
        metrics["roc_auc"] = roc_auc_score(y_true, y_score)
        metrics["average_precision"] = average_precision_score(y_true, y_score)

    top_k_table = evaluate_top_k_capture(
        grid=grid,
        score_column=score_column,
        future_count_column=future_count_column,
    )

    for _, row in top_k_table.iterrows():
        fraction_label = int(row["top_fraction"] * 100)

        metrics[f"top_{fraction_label}_capture_rate"] = row["capture_rate"]
        metrics[f"top_{fraction_label}_lift"] = row["lift_over_random"]

    return metrics

def run_temporal_ml_classification(
    events: gpd.GeoDataFrame,
    assets: gpd.GeoDataFrame | None,
    boundary: gpd.GeoDataFrame,
    analysis_crs: str,
    cutoff_date: str | pd.Timestamp,
    event_date_column: str = "event_date",
    cell_size: float = 500,
    future_window_months: int | None = 12,
    target_column: str = "future_high_event_flag",
    feature_columns: list[str] | None = None,
) -> tuple[gpd.GeoDataFrame, pd.DataFrame]:
    """
    Train and evaluate first-pass ML classifiers for future event activity.
    """
    ml_grid = build_temporal_ml_dataset(
        events=events,
        assets=assets,
        boundary=boundary,
        analysis_crs=analysis_crs,
        cutoff_date=cutoff_date,
        event_date_column=event_date_column,
        cell_size=cell_size,
        future_window_months=future_window_months,
    )

    feature_columns = get_available_feature_columns(
        grid=ml_grid,
        feature_columns=feature_columns,
    )

    X = ml_grid[feature_columns].copy()
    if target_column not in ml_grid.columns:
        raise ValueError(f"Missing target column: {target_column}")

    y = ml_grid[target_column].astype(int)

    models = {
        "logistic_regression": train_logistic_regression_classifier(),
        "random_forest": train_random_forest_classifier(),
        "hist_gradient_boosting": train_hist_gradient_boosting_classifier(),
        "gradient_boosting": train_gradient_boosting_classifier(),
    }

    metric_rows = []

    # Baseline heuristic as a reference model
    baseline_metrics = evaluate_classifier_predictions(
        grid=ml_grid,
        score_column="priority_score_baseline",
        target_column=target_column,
        future_count_column="future_event_count",
    )
    baseline_metrics["model"] = "heuristic_baseline"
    baseline_metrics["target_column"] = target_column
    metric_rows.append(baseline_metrics)

    for model_name, model in models.items():
        model.fit(X, y)

        probability = model.predict_proba(X)[:, 1]

        score_column = f"{model_name}_score"
        ml_grid[score_column] = probability.astype(float)

        metrics = evaluate_classifier_predictions(
            grid=ml_grid,
            score_column=score_column,
            target_column=target_column,
            future_count_column="future_event_count",
        )
        metrics["model"] = model_name
        metrics["target_column"] = target_column
        metric_rows.append(metrics)

    metrics_table = pd.DataFrame(metric_rows)

    ordered_columns = ["model"] + [
        column for column in metrics_table.columns
        if column != "model"
    ]

    metrics_table = metrics_table[ordered_columns]

    print("\nTemporal ML classification metrics")
    print(metrics_table)

    return ml_grid, metrics_table

def train_hist_gradient_boosting_classifier() -> Pipeline:
    """
    Create a histogram gradient boosting classifier pipeline.
    """
    return Pipeline(
        steps=[
            ("imputer", SimpleImputer(strategy="median")),
            (
                "model",
                HistGradientBoostingClassifier(
                    learning_rate=0.05,
                    max_iter=300,
                    max_leaf_nodes=15,
                    min_samples_leaf=20,
                    l2_regularization=0.1,
                    random_state=123,
                ),
            ),
        ]
    )


def train_gradient_boosting_classifier() -> Pipeline:
    """
    Create a gradient boosting classifier pipeline.
    """
    return Pipeline(
        steps=[
            ("imputer", SimpleImputer(strategy="median")),
            (
                "model",
                GradientBoostingClassifier(
                    n_estimators=200,
                    learning_rate=0.05,
                    max_depth=2,
                    min_samples_leaf=20,
                    random_state=123,
                ),
            ),
        ]
    )


def train_poisson_regressor() -> Pipeline:
    """
    Create a Poisson regression pipeline for future event counts.
    """
    return Pipeline(
        steps=[
            ("imputer", SimpleImputer(strategy="median")),
            ("scaler", StandardScaler()),
            (
                "model",
                PoissonRegressor(
                    alpha=1.0,
                    max_iter=1000,
                    solver="newton-cholesky",
                ),
            ),
        ]
    )


def train_tweedie_regressor() -> Pipeline:
    """
    Create a Tweedie regression pipeline for future event counts.

    power=1.5 is between Poisson and Gamma, often useful for
    non-negative skewed counts.
    """
    return Pipeline(
        steps=[
            ("imputer", SimpleImputer(strategy="median")),
            ("scaler", StandardScaler()),
            (
                "model",
                TweedieRegressor(
                    power=1.5,
                    alpha=1.0,
                    link="log",
                    max_iter=1000,
                    solver="newton-cholesky",
                ),
            ),
        ]
    )


def train_hist_poisson_regressor() -> Pipeline:
    """Create a histogram gradient boosting count model with Poisson loss."""
    return Pipeline(
        steps=[
            ("imputer", SimpleImputer(strategy="median")),
            (
                "model",
                HistGradientBoostingRegressor(
                    loss="poisson",
                    learning_rate=0.05,
                    max_iter=300,
                    max_leaf_nodes=15,
                    min_samples_leaf=20,
                    l2_regularization=0.1,
                    random_state=123,
                ),
            ),
        ]
    )


def train_random_forest_poisson_regressor() -> Pipeline:
    """Create a random forest count model with Poisson split criterion."""
    return Pipeline(
        steps=[
            ("imputer", SimpleImputer(strategy="median")),
            (
                "model",
                RandomForestRegressor(
                    n_estimators=300,
                    criterion="poisson",
                    max_depth=6,
                    min_samples_leaf=20,
                    min_samples_split=40,
                    max_features="sqrt",
                    random_state=123,
                    n_jobs=1,
                ),
            ),
        ]
    )

def evaluate_regression_predictions(
    grid: gpd.GeoDataFrame,
    score_column: str,
    target_count_column: str = "future_event_count",
) -> dict[str, float]:
    """
    Evaluate count predictions as both count estimates and ranking scores.
    """
    y_true = grid[target_count_column].astype(float)
    y_pred = grid[score_column].astype(float).clip(lower=0)

    metrics = {
        "total_cells": len(grid),
        "total_future_events": float(y_true.sum()),
        "mae": mean_absolute_error(y_true, y_pred),
    }

    if (y_true >= 0).all() and (y_pred > 0).all():
        metrics["mean_poisson_deviance"] = mean_poisson_deviance(y_true, y_pred)
    else:
        metrics["mean_poisson_deviance"] = np.nan

    top_k_table = evaluate_top_k_capture(
        grid=grid,
        score_column=score_column,
        future_count_column=target_count_column,
    )

    for _, row in top_k_table.iterrows():
        fraction_label = int(row["top_fraction"] * 100)
        metrics[f"top_{fraction_label}_capture_rate"] = row["capture_rate"]
        metrics[f"top_{fraction_label}_lift"] = row["lift_over_random"]

    return metrics

def run_temporal_ml_count_regression(
    events: gpd.GeoDataFrame,
    assets: gpd.GeoDataFrame | None,
    boundary: gpd.GeoDataFrame,
    analysis_crs: str,
    cutoff_date: str | pd.Timestamp,
    event_date_column: str = "event_date",
    cell_size: float = 500,
    future_window_months: int | None = 12,
    feature_columns: list[str] | None = None,
) -> tuple[gpd.GeoDataFrame, pd.DataFrame]:
    """
    Train and evaluate count regression models for future event counts.
    """
    ml_grid = build_temporal_ml_dataset(
        events=events,
        assets=assets,
        boundary=boundary,
        analysis_crs=analysis_crs,
        cutoff_date=cutoff_date,
        event_date_column=event_date_column,
        cell_size=cell_size,
        future_window_months=future_window_months,
    )

    feature_columns = get_available_feature_columns(
        grid=ml_grid,
        feature_columns=feature_columns,
    )

    X = ml_grid[feature_columns].copy()
    y = ml_grid["future_event_count"].astype(float)

    models = {
        "poisson_regressor": train_poisson_regressor(),
        "tweedie_regressor": train_tweedie_regressor(),
    }

    metric_rows = []

    baseline_metrics = evaluate_regression_predictions(
        grid=ml_grid,
        score_column="priority_score_baseline",
        target_count_column="future_event_count",
    )
    baseline_metrics["model"] = "heuristic_baseline"
    metric_rows.append(baseline_metrics)

    for model_name, model in models.items():
        model.fit(X, y)

        prediction = model.predict(X)
        prediction = np.clip(prediction, 0, None)

        score_column = f"{model_name}_score"
        ml_grid[score_column] = prediction.astype(float)

        metrics = evaluate_regression_predictions(
            grid=ml_grid,
            score_column=score_column,
            target_count_column="future_event_count",
        )
        metrics["model"] = model_name
        metric_rows.append(metrics)

    metrics_table = pd.DataFrame(metric_rows)

    ordered_columns = ["model"] + [
        column for column in metrics_table.columns
        if column != "model"
    ]

    metrics_table = metrics_table[ordered_columns]

    print("\nTemporal ML count regression metrics")
    print(metrics_table)

    return ml_grid, metrics_table

def run_supervised_temporal_holdout_classification(
    supervised_table: gpd.GeoDataFrame,
    train_cutoff_dates: list[str | pd.Timestamp],
    test_cutoff_date: str | pd.Timestamp,
    target_column: str = "future_high_event_flag",
    future_count_column: str = "future_event_count",
    feature_columns: list[str] | None = None,
) -> tuple[gpd.GeoDataFrame, pd.DataFrame]:
    """
    Train classifiers on earlier temporal cutoffs and evaluate on a later cutoff.

    This is a real temporal holdout:
        train = older cutoffs
        test  = later cutoff
    """
    supervised_table = supervised_table.copy()

    if "cutoff_date" not in supervised_table.columns:
        raise ValueError("Missing cutoff_date column.")

    supervised_table["cutoff_date"] = pd.to_datetime(
        supervised_table["cutoff_date"],
        errors="coerce",
    )

    train_cutoff_dates = [
        pd.Timestamp(cutoff_date) for cutoff_date in train_cutoff_dates
    ]
    test_cutoff_date = pd.Timestamp(test_cutoff_date)

    train_grid = supervised_table.loc[
        supervised_table["cutoff_date"].isin(train_cutoff_dates)
    ].copy()

    test_grid = supervised_table.loc[
        supervised_table["cutoff_date"] == test_cutoff_date
    ].copy()

    if train_grid.empty:
        raise ValueError("Training grid is empty.")

    if test_grid.empty:
        raise ValueError("Test grid is empty.")

    if target_column not in supervised_table.columns:
        raise ValueError(f"Missing target column: {target_column}")

    feature_columns = get_available_feature_columns(
        grid=supervised_table,
        feature_columns=feature_columns,
    )

    X_train = train_grid[feature_columns].copy()
    y_train = train_grid[target_column].astype(int)

    X_test = test_grid[feature_columns].copy()
    y_test = test_grid[target_column].astype(int)

    print("\nTemporal holdout classification")
    print(f"Train cutoffs: {[str(d.date()) for d in train_cutoff_dates]}")
    print(f"Test cutoff: {test_cutoff_date.date()}")
    print(f"Train rows: {len(train_grid):,}")
    print(f"Test rows: {len(test_grid):,}")
    print(f"Train positives: {int(y_train.sum()):,}")
    print(f"Test positives: {int(y_test.sum()):,}")

    models = {
        "logistic_regression": train_logistic_regression_classifier(),
        "random_forest": train_random_forest_classifier(),
        "hist_gradient_boosting": train_hist_gradient_boosting_classifier(),
        "gradient_boosting": train_gradient_boosting_classifier(),
    }

    metric_rows = []

    baseline_metrics = evaluate_classifier_predictions(
        grid=test_grid,
        score_column="priority_score_baseline",
        target_column=target_column,
        future_count_column=future_count_column,
    )
    baseline_metrics["model"] = "heuristic_baseline"
    baseline_metrics["target_column"] = target_column
    baseline_metrics["train_cutoffs"] = ",".join(
        str(d.date()) for d in train_cutoff_dates
    )
    baseline_metrics["test_cutoff"] = str(test_cutoff_date.date())
    metric_rows.append(baseline_metrics)

    for model_name, model in models.items():
        model.fit(X_train, y_train)

        probability = model.predict_proba(X_test)[:, 1]

        score_column = f"{model_name}_holdout_score"
        test_grid[score_column] = probability.astype(float)

        metrics = evaluate_classifier_predictions(
            grid=test_grid,
            score_column=score_column,
            target_column=target_column,
            future_count_column=future_count_column,
        )

        metrics["model"] = model_name
        metrics["target_column"] = target_column
        metrics["train_cutoffs"] = ",".join(
            str(d.date()) for d in train_cutoff_dates
        )
        metrics["test_cutoff"] = str(test_cutoff_date.date())

        metric_rows.append(metrics)

    metrics_table = pd.DataFrame(metric_rows)

    ordered_columns = ["model", "target_column", "train_cutoffs", "test_cutoff"] + [
        column
        for column in metrics_table.columns
        if column not in ["model", "target_column", "train_cutoffs", "test_cutoff"]
    ]

    metrics_table = metrics_table[ordered_columns]

    print("\nTemporal holdout classification metrics")
    with pd.option_context(
            "display.max_columns", None,
            "display.width", 240,
            "display.max_colwidth", 80,
    ):
        print(metrics_table)

    return test_grid, metrics_table

def run_supervised_temporal_holdout_count_regression(
    supervised_table: gpd.GeoDataFrame,
    train_cutoff_dates: list[str | pd.Timestamp],
    test_cutoff_date: str | pd.Timestamp,
    target_count_column: str = "future_event_count",
    feature_columns: list[str] | None = None,
) -> tuple[gpd.GeoDataFrame, pd.DataFrame]:
    """
    Train count regressors on earlier cutoffs and evaluate on a later cutoff.
    """
    supervised_table = supervised_table.copy()

    if "cutoff_date" not in supervised_table.columns:
        raise ValueError("Missing cutoff_date column.")

    supervised_table["cutoff_date"] = pd.to_datetime(
        supervised_table["cutoff_date"],
        errors="coerce",
    )

    train_cutoff_dates = [
        pd.Timestamp(cutoff_date) for cutoff_date in train_cutoff_dates
    ]
    test_cutoff_date = pd.Timestamp(test_cutoff_date)

    train_grid = supervised_table.loc[
        supervised_table["cutoff_date"].isin(train_cutoff_dates)
    ].copy()

    test_grid = supervised_table.loc[
        supervised_table["cutoff_date"] == test_cutoff_date
    ].copy()

    if train_grid.empty:
        raise ValueError("Training grid is empty.")

    if test_grid.empty:
        raise ValueError("Test grid is empty.")

    if target_count_column not in supervised_table.columns:
        raise ValueError(f"Missing target count column: {target_count_column}")

    feature_columns = get_available_feature_columns(
        grid=supervised_table,
        feature_columns=feature_columns,
    )

    X_train = train_grid[feature_columns].copy()
    y_train = train_grid[target_count_column].astype(float)

    X_test = test_grid[feature_columns].copy()

    print("\nTemporal holdout count regression")
    print(f"Train cutoffs: {[str(d.date()) for d in train_cutoff_dates]}")
    print(f"Test cutoff: {test_cutoff_date.date()}")
    print(f"Train rows: {len(train_grid):,}")
    print(f"Test rows: {len(test_grid):,}")

    models = {
        "poisson_regressor": train_poisson_regressor(),
        "tweedie_regressor": train_tweedie_regressor(),
    }

    metric_rows = []

    baseline_metrics = evaluate_regression_predictions(
        grid=test_grid,
        score_column="priority_score_baseline",
        target_count_column=target_count_column,
    )
    baseline_metrics["model"] = "heuristic_baseline"
    baseline_metrics["train_cutoffs"] = ",".join(
        str(d.date()) for d in train_cutoff_dates
    )
    baseline_metrics["test_cutoff"] = str(test_cutoff_date.date())
    metric_rows.append(baseline_metrics)

    for model_name, model in models.items():
        model.fit(X_train, y_train)

        prediction = model.predict(X_test)
        prediction = np.clip(prediction, 0, None)

        score_column = f"{model_name}_holdout_score"
        test_grid[score_column] = prediction.astype(float)

        metrics = evaluate_regression_predictions(
            grid=test_grid,
            score_column=score_column,
            target_count_column=target_count_column,
        )

        metrics["model"] = model_name
        metrics["train_cutoffs"] = ",".join(
            str(d.date()) for d in train_cutoff_dates
        )
        metrics["test_cutoff"] = str(test_cutoff_date.date())

        metric_rows.append(metrics)

    metrics_table = pd.DataFrame(metric_rows)

    ordered_columns = ["model", "train_cutoffs", "test_cutoff"] + [
        column
        for column in metrics_table.columns
        if column not in ["model", "train_cutoffs", "test_cutoff"]
    ]

    metrics_table = metrics_table[ordered_columns]

    print("\nTemporal holdout count regression metrics")
    with pd.option_context(
            "display.max_columns", None,
            "display.width", 240,
            "display.max_colwidth", 80,
    ):
        print(metrics_table)

    return test_grid, metrics_table

def build_month_end_cutoffs(
    start_date: str,
    end_date: str,
) -> list[pd.Timestamp]:
    """
    Build monthly cutoff dates using month-end timestamps.
    """
    return list(
        pd.date_range(
            start=start_date,
            end=end_date,
            freq="ME",
        )
    )



def evaluate_prioritization_benchmarks(grid, top_fractions=None):
    """Compare rankings on identical cells and targets, independently by cutoff."""
    methods = {"heuristic_baseline":"priority_score_baseline", "historical_frequency":"event_count",
               "recent_frequency_1y":"event_count_1y"}
    groups = grid.groupby("cutoff_date", sort=True) if "cutoff_date" in grid else [(None, grid)]
    tables = []
    for cutoff, frame in groups:
        for method, score in methods.items():
            if score not in frame:
                continue
            metrics = evaluate_top_k_capture(frame, score_column=score, top_fractions=top_fractions)
            metrics["method"] = method
            metrics["score_column"] = score
            if cutoff is not None:
                metrics["cutoff_date"] = cutoff
            for column in ("future_window_months", "future_window_end"):
                if column in frame:
                    metrics[column] = frame[column].iloc[0]
            tables.append(metrics)
    result = pd.concat(tables, ignore_index=True)
    keys = (["cutoff_date"] if "cutoff_date" in result else []) + ["top_fraction"]
    reference = result.loc[result.method.eq("historical_frequency"), keys+["capture_rate"]].rename(columns={"capture_rate":"historical_capture_rate"})
    result = result.merge(reference, on=keys, how="left")
    result["capture_delta_vs_historical"] = result.capture_rate - result.historical_capture_rate
    return result


def evaluate_top_k_by_cutoff(grid, score_column, future_count_column="future_event_count"):
    """Select a separate Top-K cell budget at each reference date."""
    if "cutoff_date" not in grid or grid.empty:
        raise ValueError("Per-cutoff ranking requires a nonempty table with cutoff_date.")
    table = grid.copy()
    table["cutoff_date"] = pd.to_datetime(table.cutoff_date, errors="raise")
    if table.cutoff_date.isna().any():
        raise ValueError("Missing cutoff_date in per-cutoff ranking.")
    rows = []
    for cutoff, frame in table.groupby("cutoff_date", sort=True):
        metrics = evaluate_top_k_capture(frame, score_column=score_column, future_count_column=future_count_column)
        metrics["cutoff_date"] = cutoff
        metrics["score_column"] = score_column
        metrics["ranking_scope"] = "separate_top_k_per_cutoff"
        for column in ("future_window_months", "future_window_end", "future_window_end_exclusive"):
            if column in frame:
                if frame[column].nunique(dropna=False) != 1:
                    raise ValueError(f"Inconsistent {column} within cutoff {cutoff}.")
                metrics[column] = frame[column].iloc[0]
        rows.append(metrics)
    return pd.concat(rows, ignore_index=True)


def summarize_monthly_top_k(grid, score_column, pooled_metrics, future_count_column="future_event_count"):
    detail = evaluate_top_k_by_cutoff(grid, score_column, future_count_column)
    result = {"global_"+key:value for key,value in pooled_metrics.items() if key.startswith("top_")}
    result.update(global_top_k_scope="global_cell_cutoff_pool", primary_top_k_scope="monthly_equal_weight_mean",
                  evaluation_cutoff_count=int(detail.cutoff_date.nunique()),
                  zero_target_cutoff_count=int(detail.loc[detail.total_future_events.eq(0), "cutoff_date"].nunique()))
    for fraction, group in detail.groupby("top_fraction"):
        label = int(round(fraction * 100))
        total = group.total_future_events.sum()
        result[f"monthly_mean_top_{label}_capture_rate"] = float(group.capture_rate.mean())
        result[f"monthly_mean_top_{label}_lift"] = float(group.lift_over_random.mean())
        weighted = float(group.captured_future_events.sum()/total) if total else 0.0
        result[f"monthly_weighted_top_{label}_capture_rate"] = weighted
        result[f"monthly_weighted_top_{label}_lift"] = weighted/fraction
    return result



def monthly_evaluation_metrics(grid, score_column, pooled_metrics, future_count_column="future_event_count"):
    """Monthly output contract: every Top-K column names its aggregation."""
    result = {key:value for key,value in pooled_metrics.items() if not key.startswith("top_")}
    result.update(summarize_monthly_top_k(grid, score_column, pooled_metrics, future_count_column))
    return result


def order_monthly_metric_columns(table):
    """Present identity and the primary equal-cutoff metrics before alternatives."""
    first = [key for key in ("experiment", "model", "prediction_kind", "primary_top_k_scope") if key in table]
    first += [key for key in table if key.startswith("monthly_mean_top_")]
    return table[first + [key for key in table if key not in first]]

def monthly_model_ranking_report(grid, model_metrics, future_count_column="future_event_count"):
    reports = []
    for model in model_metrics.model.unique():
        score = "priority_score_baseline" if model == "heuristic_baseline" else f"{model}_monthly_score"
        report = evaluate_top_k_by_cutoff(grid, score, future_count_column)
        report["model"] = model
        reports.append(report)
    return pd.concat(reports, ignore_index=True)
