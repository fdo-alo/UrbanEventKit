from pathlib import Path

import geopandas as gpd
import pandas as pd

from urbanriskkit.export import save_gpkg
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

def run_monthly_ablation_evaluation(config_path: str | Path) -> None:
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

    classification_metric_tables = []
    regression_metric_tables = []

    for experiment_name, feature_columns in ABLATION_FEATURE_SETS.items():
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

    classification_csv = output_dir / "monthly_ablation_classification_metrics.csv"
    regression_csv = output_dir / "monthly_ablation_regression_metrics.csv"

    classification_all.to_csv(
        classification_csv,
        index=False,
    )

    regression_all.to_csv(
        regression_csv,
        index=False,
    )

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
                    "top_5_lift",
                    "top_10_lift",
                    "top_20_lift",
                    "top_30_lift",
                ]
            ].sort_values(
                ["top_30_lift", "top_5_lift"],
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
                    "top_5_lift",
                    "top_10_lift",
                    "top_20_lift",
                    "top_30_lift",
                ]
            ].sort_values(
                ["top_30_lift", "top_5_lift"],
                ascending=False,
            )
        )

    print(f"\nSaved ablation classification metrics: {classification_csv}")
    print(f"Saved ablation regression metrics: {regression_csv}")
