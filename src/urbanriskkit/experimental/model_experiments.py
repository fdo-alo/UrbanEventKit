import numpy as np
import pandas as pd
import geopandas as gpd

from urbanriskkit.modeling import (
    evaluate_classifier_predictions,
    evaluate_regression_predictions,
    get_available_feature_columns,
    train_gradient_boosting_classifier,
    train_hist_gradient_boosting_classifier,
    train_hist_poisson_regressor,
    train_logistic_regression_classifier,
    train_random_forest_classifier,
    train_random_forest_poisson_regressor,
)

BASE_ML_FEATURE_COLUMNS = [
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

WEATHER_ML_FEATURE_COLUMNS = [
    "precip_mm_1d",
    "precip_mm_3d",
    "precip_mm_7d",
    "precip_mm_30d",
    "precip_mm_90d",
    "precip_mm_365d",
    "rain_days_7d",
    "rain_days_30d",
    "rain_days_90d",
    "max_precip_mm_1d_30d",
    "max_precip_mm_1d_90d",
    "days_since_last_precip",
    "days_since_last_heavy_precip",
    "tmax_c_mean_30d",
    "tmin_c_mean_30d",
    "tavg_est_c_mean_30d",
    "cutoff_month",
    "cutoff_quarter",
    "is_wet_season",
    "is_dry_season",
]

TRASH_ML_FEATURE_COLUMNS = [
    "trash_event_count",
    "trash_event_count_90d",
    "trash_event_count_1y",
    "trash_event_count_3y",
    "trash_event_density",
    "trash_per_asset",
    "days_since_last_trash_event",
]

TRASH_WEATHER_INTERACTION_COLUMNS = [
    "trash_rain_30d_interaction",
    "trash_rain_90d_interaction",
    "trash_heavy_rain_interaction",
    "trash_per_asset_rain_30d",
    "recent_trash_rain_days_30d",
    "log_trash_event_count_90d",
    "log_precip_mm_30d",
    "log_trash_rain_30d_interaction",
]

EXPERIMENTAL_ML_FEATURE_COLUMNS = (
    BASE_ML_FEATURE_COLUMNS
    + WEATHER_ML_FEATURE_COLUMNS
    + TRASH_ML_FEATURE_COLUMNS
    + TRASH_WEATHER_INTERACTION_COLUMNS
)

def run_monthly_temporal_holdout_classification(
    supervised_table: gpd.GeoDataFrame,
    train_end_date: str = "2021-12-31",
    test_year: int = 2022,
    target_column: str = "future_high_event_flag",
    future_count_column: str = "future_event_count",
    feature_columns: list[str] | None = None,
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

    train_data = supervised_table.loc[
        supervised_table["cutoff_date"] <= train_end_date
    ].copy()

    test_data = supervised_table.loc[
        supervised_table["cutoff_date"].dt.year == test_year
    ].copy()

    if train_data.empty:
        raise ValueError("Training data is empty.")

    if test_data.empty:
        raise ValueError("Test data is empty.")

    if feature_columns is None:
        feature_columns = get_available_feature_columns(
            train_data,
            EXPERIMENTAL_ML_FEATURE_COLUMNS,
        )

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

    X_train = train_data[feature_columns].replace(
        [np.inf, -np.inf],
        np.nan,
    ).fillna(0)

    y_train = train_data[target_column].astype(int)

    X_test = test_data[feature_columns].replace(
        [np.inf, -np.inf],
        np.nan,
    ).fillna(0)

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
        score_column="risk_score_baseline",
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

    metrics_table = pd.DataFrame(metrics_rows)

    print("\nMonthly temporal holdout classification metrics")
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

    train_data = supervised_table.loc[
        supervised_table["cutoff_date"] <= train_end_date
    ].copy()

    test_data = supervised_table.loc[
        supervised_table["cutoff_date"].dt.year == test_year
    ].copy()

    if train_data.empty:
        raise ValueError("Training data is empty.")

    if test_data.empty:
        raise ValueError("Test data is empty.")

    if feature_columns is None:
        feature_columns = get_available_feature_columns(
            train_data,
            EXPERIMENTAL_ML_FEATURE_COLUMNS,
        )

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

    X_train = train_data[feature_columns].replace(
        [np.inf, -np.inf],
        np.nan,
    ).fillna(0)

    y_train = train_data[target_count_column].astype(float)

    X_test = test_data[feature_columns].replace(
        [np.inf, -np.inf],
        np.nan,
    ).fillna(0)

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
        score_column="risk_score_baseline",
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

    metrics_table = pd.DataFrame(metrics_rows)

    print("\nMonthly temporal holdout count regression metrics")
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
