import numpy as np
import pandas as pd
import geopandas as gpd

from urbaneventkit.modeling import (
    temporal_target_end,
    monthly_evaluation_metrics,
    order_monthly_metric_columns,
    evaluate_classifier_predictions,
    evaluate_regression_predictions,
    train_gradient_boosting_classifier,
    train_hist_gradient_boosting_classifier,
    train_hist_poisson_regressor,
    train_logistic_regression_classifier,
    train_random_forest_classifier,
    train_random_forest_poisson_regressor,
)


def _monthly_predictors(data, feature_columns, coverage_masked_columns):
    predictors = data[feature_columns].replace([np.inf, -np.inf], np.nan)
    zero_fill = [column for column in feature_columns if column not in coverage_masked_columns]
    predictors[zero_fill] = predictors[zero_fill].fillna(0)
    return predictors


def split_monthly_holdout(table, train_end_date, test_year):
    """Purge training labels unavailable at the information boundary."""
    table = table.copy()
    table["cutoff_date"] = pd.to_datetime(table["cutoff_date"], errors="raise")
    if "future_window_months" in table:
        horizons = pd.to_numeric(table["future_window_months"], errors="raise")
        if horizons.isna().any() or (horizons <= 0).any() or (horizons % 1 != 0).any():
            raise ValueError("future_window_months must contain positive integers.")
        ends = pd.Series([temporal_target_end(c, h) for c, h in
                          zip(table.cutoff_date, horizons)], index=table.index)
        if "future_window_end" in table and not pd.to_datetime(table.future_window_end).equals(ends):
            raise ValueError("future_window_end disagrees with calendar-month horizon.")
        table["future_window_end"] = ends
    elif "future_window_end" in table:
        table["future_window_end"] = pd.to_datetime(table.future_window_end, errors="raise")
    else:
        raise ValueError("Missing future_window_end/future_window_months; rebuild supervised table.")
    if table.cutoff_date.isna().any() or table.future_window_end.isna().any() or (table.future_window_end <= table.cutoff_date).any():
        raise ValueError("Invalid cutoff or future window end.")
    boundary = pd.Timestamp(train_end_date)
    if boundary >= pd.Timestamp(int(test_year), 1, 1):
        raise ValueError("Training information boundary must precede the test year.")
    from urbaneventkit.date_boundaries import cutoff_end_exclusive
    table["future_window_end_exclusive"] = table.future_window_end.map(cutoff_end_exclusive)
    train = table.loc[table.future_window_end_exclusive <= cutoff_end_exclusive(boundary)].copy()
    test = table.loc[table.cutoff_date.dt.year == int(test_year)].copy()
    if train.empty or test.empty:
        raise ValueError("Training data or test data is empty after purging unavailable labels.")
    summary = {
        "last_train_cutoff": str(train.cutoff_date.max().date()),
        "last_train_target_end": str(train.future_window_end.max().date()),
        "first_test_cutoff": str(test.cutoff_date.min().date()),
    }
    print(f"Temporal split: {summary}")
    return train, test, summary


def run_monthly_temporal_holdout_classification(
    supervised_table: gpd.GeoDataFrame,
    train_end_date: str = "2021-12-31",
    test_year: int = 2022,
    target_column: str = "future_high_event_flag",
    future_count_column: str = "future_event_count",
    feature_columns: list[str] | None = None,
    *,
    coverage_masked_columns: frozenset[str] = frozenset(),
) -> tuple[gpd.GeoDataFrame, pd.DataFrame]:
    """
    Train classification models on monthly cutoffs before train_end_date
    and evaluate them on all monthly cutoffs in test_year.
    """
    supervised_table = supervised_table.copy()

    supervised_table["cutoff_date"] = pd.to_datetime(
        supervised_table["cutoff_date"],
        errors="coerce",
    )

    train_end_date = pd.Timestamp(train_end_date)

    train_data, test_data, split_summary = split_monthly_holdout(
        supervised_table, train_end_date, test_year,
    )

    if train_data.empty:
        raise ValueError("Training data is empty.")

    if test_data.empty:
        raise ValueError("Test data is empty.")

    if feature_columns is None:
        from urbaneventkit.experimental.source_features import base_registry
        feature_columns = list(base_registry(train_data))

    feature_columns = [
        column for column in feature_columns
        if column in train_data.columns and column in test_data.columns
    ]

    print("\nMonthly temporal holdout classification")
    print(f"Train end date: {train_end_date.date()}")
    print(f"Test year: {test_year}")
    print(f"Train rows: {len(train_data):,}")
    print(f"Test rows: {len(test_data):,}")
    print(f"Train positives: {int(train_data[target_column].sum()):,}")
    print(f"Test positives: {int(test_data[target_column].sum()):,}")
    print(f"Feature columns: {feature_columns}")

    X_train = _monthly_predictors(train_data, feature_columns, coverage_masked_columns)

    y_train = train_data[target_column].astype(int)

    X_test = _monthly_predictors(test_data, feature_columns, coverage_masked_columns)

    y_test = test_data[target_column].astype(int)

    result_grid = test_data.copy()

    models = {
        "logistic_regression": train_logistic_regression_classifier(),
        "random_forest": train_random_forest_classifier(),
        "hist_gradient_boosting": train_hist_gradient_boosting_classifier(),
        "gradient_boosting": train_gradient_boosting_classifier(),
    }

    for model_name, model in models.items():
        print(f"Training monthly classifier: {model_name}", flush=True)
        model.fit(X_train, y_train)
        print(f"Completed monthly classifier: {model_name}", flush=True)

    metrics_rows = []

    baseline_metrics = evaluate_classifier_predictions(
        grid=result_grid,
        score_column="priority_score_baseline",
        target_column=target_column,
        future_count_column=future_count_column,
    )

    baseline_metrics["model"] = "heuristic_baseline"
    baseline_metrics["target_column"] = target_column
    baseline_metrics["train_end_date"] = str(train_end_date.date())
    baseline_metrics["test_year"] = test_year

    metrics_rows.append(baseline_metrics)

    for model_name, model in models.items():
        score_column = f"{model_name}_monthly_score"

        result_grid[score_column] = model.predict_proba(X_test)[:, 1]

        model_metrics = evaluate_classifier_predictions(
            grid=result_grid,
            score_column=score_column,
            target_column=target_column,
            future_count_column=future_count_column,
        )

        model_metrics["model"] = model_name
        model_metrics["target_column"] = target_column
        model_metrics["train_end_date"] = str(train_end_date.date())
        model_metrics["test_year"] = test_year

        metrics_rows.append(model_metrics)

    metrics_table = pd.DataFrame([
        monthly_evaluation_metrics(result_grid,
            "priority_score_baseline" if row["model"] == "heuristic_baseline" else f"{row['model']}_monthly_score",
            row, future_count_column) for row in metrics_rows
    ])
    for key, value in split_summary.items():
        metrics_table[key] = value
    metrics_table["forecast_horizons_months"] = ",".join(str(v) for v in sorted(test_data.get("future_window_months", pd.Series(dtype=int)).unique()))
    metrics_table["test_target_end"] = str(test_data.future_window_end.max().date())

    metrics_table["classification_metric_scope"] = "pooled_cell_cutoff_observations"
    metrics_table["prediction_kind"] = np.where(metrics_table.model.eq("heuristic_baseline"), "priority_index", "class_probability_uncalibrated")
    metrics_table = order_monthly_metric_columns(metrics_table)
    print("\nMonthly temporal holdout classification metrics (primary: monthly equal-weight mean)")
    with pd.option_context(
        "display.max_columns",
        None,
        "display.width",
        240,
    ):
        print(metrics_table)

    result_grid = gpd.GeoDataFrame(
        result_grid,
        geometry="geometry",
        crs=supervised_table.crs,
    )

    return result_grid, metrics_table

def run_monthly_temporal_holdout_count_regression(
    supervised_table: gpd.GeoDataFrame,
    train_end_date: str = "2021-12-31",
    test_year: int = 2022,
    target_count_column: str = "future_event_count",
    feature_columns: list[str] | None = None,
    *,
    coverage_masked_columns: frozenset[str] = frozenset(),
) -> tuple[gpd.GeoDataFrame, pd.DataFrame]:
    """
    Train count regression models on monthly cutoffs before train_end_date
    and evaluate them on all monthly cutoffs in test_year.
    """
    supervised_table = supervised_table.copy()

    supervised_table["cutoff_date"] = pd.to_datetime(
        supervised_table["cutoff_date"],
        errors="coerce",
    )

    train_end_date = pd.Timestamp(train_end_date)

    train_data, test_data, split_summary = split_monthly_holdout(
        supervised_table, train_end_date, test_year,
    )

    if train_data.empty:
        raise ValueError("Training data is empty.")

    if test_data.empty:
        raise ValueError("Test data is empty.")

    if feature_columns is None:
        from urbaneventkit.experimental.source_features import base_registry
        feature_columns = list(base_registry(train_data))

    feature_columns = [
        column for column in feature_columns
        if column in train_data.columns and column in test_data.columns
    ]

    print("\nMonthly temporal holdout count regression")
    print(f"Train end date: {train_end_date.date()}")
    print(f"Test year: {test_year}")
    print(f"Train rows: {len(train_data):,}")
    print(f"Test rows: {len(test_data):,}")
    print(f"Total train future events: {train_data[target_count_column].sum():,.0f}")
    print(f"Total test future events: {test_data[target_count_column].sum():,.0f}")
    print(f"Feature columns: {feature_columns}")

    X_train = _monthly_predictors(train_data, feature_columns, coverage_masked_columns)

    y_train = train_data[target_count_column].astype(float)

    X_test = _monthly_predictors(test_data, feature_columns, coverage_masked_columns)

    y_test = test_data[target_count_column].astype(float)

    result_grid = test_data.copy()

    models = {
        "hist_poisson_regressor": train_hist_poisson_regressor(),
        "random_forest_poisson_regressor": train_random_forest_poisson_regressor(),
    }

    for model_name, model in models.items():
        print(f"Training monthly regressor: {model_name}", flush=True)
        model.fit(X_train, y_train)
        print(f"Completed monthly regressor: {model_name}", flush=True)

    metrics_rows = []

    baseline_metrics = evaluate_regression_predictions(
        grid=result_grid,
        score_column="priority_score_baseline",
        target_count_column=target_count_column,
    )

    baseline_metrics["model"] = "heuristic_baseline"
    baseline_metrics["train_end_date"] = str(train_end_date.date())
    baseline_metrics["test_year"] = test_year

    metrics_rows.append(baseline_metrics)

    for model_name, model in models.items():
        score_column = f"{model_name}_monthly_score"

        result_grid[score_column] = model.predict(X_test)
        result_grid[score_column] = np.clip(
            result_grid[score_column],
            a_min=0,
            a_max=None,
        )

        model_metrics = evaluate_regression_predictions(
            grid=result_grid,
            score_column=score_column,
            target_count_column=target_count_column,
        )

        model_metrics["model"] = model_name
        model_metrics["train_end_date"] = str(train_end_date.date())
        model_metrics["test_year"] = test_year

        metrics_rows.append(model_metrics)

    metrics_table = pd.DataFrame([
        monthly_evaluation_metrics(result_grid,
            "priority_score_baseline" if row["model"] == "heuristic_baseline" else f"{row['model']}_monthly_score",
            row, target_count_column) for row in metrics_rows
    ])
    for key, value in split_summary.items():
        metrics_table[key] = value
    metrics_table["forecast_horizons_months"] = ",".join(str(v) for v in sorted(test_data.get("future_window_months", pd.Series(dtype=int)).unique()))
    metrics_table["test_target_end"] = str(test_data.future_window_end.max().date())

    metrics_table["prediction_kind"] = np.where(metrics_table.model.eq("heuristic_baseline"), "priority_index", "estimated_event_count")
    metrics_table["count_error_comparable"] = ~metrics_table.model.eq("heuristic_baseline")
    metrics_table = order_monthly_metric_columns(metrics_table)
    print("\nMonthly temporal holdout count regression metrics (primary: monthly equal-weight mean)")
    with pd.option_context(
        "display.max_columns",
        None,
        "display.width",
        240,
    ):
        print(metrics_table)

    result_grid = gpd.GeoDataFrame(
        result_grid,
        geometry="geometry",
        crs=supervised_table.crs,
    )

    return result_grid, metrics_table
