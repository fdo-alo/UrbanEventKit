from pathlib import Path

import geopandas as gpd
import pandas as pd

from urbanriskkit.export import save_gpkg, save_csv
from urbanriskkit.experimental.model_experiments import (
    BASE_ML_FEATURE_COLUMNS,
    TRASH_ML_FEATURE_COLUMNS,
    TRASH_WEATHER_INTERACTION_COLUMNS,
    WEATHER_ML_FEATURE_COLUMNS,
    run_monthly_temporal_holdout_classification,
    run_monthly_temporal_holdout_count_regression,
)
from urbanriskkit.pipeline_config import (
    get_pipeline_config,
    get_pipeline_layer,
    get_pipeline_path,
    load_city_config,
)
from urbanriskkit.validation import validate_city_config

ABLATION_FEATURE_SETS = {
    "base": BASE_ML_FEATURE_COLUMNS,
    "base_weather": BASE_ML_FEATURE_COLUMNS + WEATHER_ML_FEATURE_COLUMNS,
    "base_trash": BASE_ML_FEATURE_COLUMNS + TRASH_ML_FEATURE_COLUMNS,
    "base_weather_trash": (
        BASE_ML_FEATURE_COLUMNS
        + WEATHER_ML_FEATURE_COLUMNS
        + TRASH_ML_FEATURE_COLUMNS
    ),
    "base_trash_weather_interactions": (
        BASE_ML_FEATURE_COLUMNS
        + TRASH_ML_FEATURE_COLUMNS
        + WEATHER_ML_FEATURE_COLUMNS
        + TRASH_WEATHER_INTERACTION_COLUMNS
    ),
}

ASSET_FEATURE_COLUMNS = {"asset_count", "asset_density", "event_per_asset"}


def available_ablation_feature_sets(table):
    """Asset comparison changes only input columns, keeping rows/models/splits fixed."""
    result = {}
    seen = set()
    for name, columns in ABLATION_FEATURE_SETS.items():
        available = [c for c in columns if c in table]
        signature = tuple(available)
        if signature and signature not in seen:
            result[name] = available
            seen.add(signature)
    if "asset_count" in table and table["asset_count"].notna().any():
        events = [c for c in BASE_ML_FEATURE_COLUMNS if c in table and c not in ASSET_FEATURE_COLUMNS]
        result["events_only"] = events
        result["events_plus_assets"] = [c for c in BASE_ML_FEATURE_COLUMNS if c in table]
    return result


def run_monthly_ablation_evaluation(config_path: str | Path, options: dict | None = None) -> None:
    """
    Run monthly temporal holdout ablation experiments.

    Compares:
        base
        base + weather
        base + trash
        base + weather + trash
    """
    config = load_city_config(config_path)
    validate_city_config(config)
    pipeline_config = get_pipeline_config(config)

    monthly_supervised_gpkg = get_pipeline_path(
        config,
        "monthly_supervised_gpkg",
        f"data_processed/{config.get('city', 'city')}/monthly_supervised_grid_table.gpkg",
    )

    train_end_date = pipeline_config.get(
        "monthly_train_end",
        "2021-12-31",
    )

    test_year = int(
        pipeline_config.get(
            "monthly_test_year",
            2022,
        )
    )

    output_dir = get_pipeline_path(
        config,
        "ablation_output_dir",
        f"outputs/reports/{config.get('city', 'city')}",
    )
    output_dir.mkdir(parents=True, exist_ok=True)

    gpkg_output_dir = get_pipeline_path(
        config,
        "ablation_gpkg_dir",
        f"data_processed/{config.get('city', 'city')}",
    )
    gpkg_output_dir.mkdir(parents=True, exist_ok=True)
    city_slug = str(config.get("city", "city"))

    monthly_supervised = gpd.read_file(
        monthly_supervised_gpkg,
        layer=get_pipeline_layer(
            config,
            "monthly_supervised_layer",
            "monthly_supervised_grid_table_weather",
        ),
    )

    from urbanriskkit.temporal import temporal_report_path
    import json
    report_path = temporal_report_path(config)
    stored = json.loads(report_path.read_text(encoding="utf-8"))["effective_parameters"] if report_path.exists() else {}
    effective = {**stored, **pipeline_config, **(options or {})}
    train_end_date = effective.get("monthly_train_end")
    test_year = effective.get("monthly_test_year")
    if train_end_date is None or test_year is None:
        raise ValueError("Rebuild monthly table to record temporal parameters before ablation.")

    classification_metric_tables = []
    regression_metric_tables = []
    classification_cutoff_tables = []
    regression_cutoff_tables = []

    for experiment_name, feature_columns in available_ablation_feature_sets(monthly_supervised).items():
        print(f"\nRunning monthly ablation experiment: {experiment_name}")
        print(f"Requested feature count: {len(feature_columns)}")

        classification_grid, classification_metrics = (
            run_monthly_temporal_holdout_classification(
                supervised_table=monthly_supervised,
                train_end_date=train_end_date,
                test_year=test_year,
                feature_columns=feature_columns,
            )
        )

        regression_grid, regression_metrics = (
            run_monthly_temporal_holdout_count_regression(
                supervised_table=monthly_supervised,
                train_end_date=train_end_date,
                test_year=test_year,
                feature_columns=feature_columns,
            )
        )

        classification_metrics["experiment"] = experiment_name
        regression_metrics["experiment"] = experiment_name
        classification_metrics["feature_columns"] = ",".join(feature_columns)
        regression_metrics["feature_columns"] = ",".join(feature_columns)

        from urbanriskkit.modeling import monthly_model_ranking_report
        for grid, metrics, tables in ((classification_grid, classification_metrics, classification_cutoff_tables),
                                      (regression_grid, regression_metrics, regression_cutoff_tables)):
            detail = monthly_model_ranking_report(grid, metrics)
            detail["experiment"] = experiment_name
            detail["feature_columns"] = ",".join(feature_columns)
            tables.append(detail)
        classification_metric_tables.append(classification_metrics)
        regression_metric_tables.append(regression_metrics)

        save_gpkg(
            classification_grid,
            output_path=gpkg_output_dir / f"{city_slug}_monthly_ablation_classification_{experiment_name}.gpkg",
            layer=f"monthly_ablation_classification_{experiment_name}",
        )

        save_gpkg(
            regression_grid,
            output_path=gpkg_output_dir / f"{city_slug}_monthly_ablation_regression_{experiment_name}.gpkg",
            layer=f"monthly_ablation_regression_{experiment_name}",
        )

    classification_all = pd.concat(
        classification_metric_tables,
        ignore_index=True,
    )

    regression_all = pd.concat(
        regression_metric_tables,
        ignore_index=True,
    )

    from urbanriskkit.modeling import order_monthly_metric_columns
    classification_all = order_monthly_metric_columns(classification_all)
    regression_all = order_monthly_metric_columns(regression_all)

    classification_csv = output_dir / "monthly_ablation_classification_metrics.csv"
    regression_csv = output_dir / "monthly_ablation_regression_metrics.csv"

    from urbanriskkit.pipeline_config import metrics_by_cutoff_path
    save_csv(pd.concat(classification_cutoff_tables, ignore_index=True), metrics_by_cutoff_path(classification_csv), index=False)
    save_csv(pd.concat(regression_cutoff_tables, ignore_index=True), metrics_by_cutoff_path(regression_csv), index=False)
    save_csv(classification_all, classification_csv, index=False)

    save_csv(regression_all, regression_csv, index=False)

    print("\nMonthly ablation classification summary")
    with pd.option_context(
        "display.max_columns",
        None,
        "display.width",
        240,
    ):
        print(
            classification_all[
                [
                    "experiment",
                    "model",
                    "roc_auc",
                    "average_precision",
                    "monthly_mean_top_5_lift",
                    "monthly_mean_top_10_lift",
                    "monthly_mean_top_20_lift",
                    "monthly_mean_top_30_lift",
                ]
            ].sort_values(
                ["monthly_mean_top_30_lift", "monthly_mean_top_5_lift"],
                ascending=False,
            )
        )

    print("\nMonthly ablation regression summary")
    with pd.option_context(
        "display.max_columns",
        None,
        "display.width",
        240,
    ):
        print(
            regression_all[
                [
                    "experiment",
                    "model",
                    "mae",
                    "mean_poisson_deviance",
                    "monthly_mean_top_5_lift",
                    "monthly_mean_top_10_lift",
                    "monthly_mean_top_20_lift",
                    "monthly_mean_top_30_lift",
                ]
            ].sort_values(
                ["monthly_mean_top_30_lift", "monthly_mean_top_5_lift"],
                ascending=False,
            )
        )

    print(f"\nSaved ablation classification metrics: {classification_csv}")
    print(f"Saved ablation regression metrics: {regression_csv}")
