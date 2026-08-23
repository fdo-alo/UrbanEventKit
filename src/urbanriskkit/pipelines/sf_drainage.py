from __future__ import annotations

from pathlib import Path

import geopandas as gpd
import pandas as pd

from urbanriskkit.cleaning import build_geometry, normalize_dataset
from urbanriskkit.export import save_gpkg
from urbanriskkit.features import build_grid_features
from urbanriskkit.geo_cleaning import prepare_geodataframe
from urbanriskkit.grid import build_risk_grid
from urbanriskkit.io import download_dataset, load_dataset
from urbanriskkit.modeling import (
    build_supervised_grid_table,
    evaluate_baseline_multiple_cutoffs,
    evaluate_baseline_temporal_split,
    make_ml_table,
    run_temporal_ml_classification,
    run_temporal_ml_count_regression,
)
from urbanriskkit.pipeline_config import (
    get_dataset_name,
    get_pipeline_config,
    get_pipeline_layer,
    get_pipeline_path,
    load_city_config,
)
from urbanriskkit.qa import (
    report_asset_dataset_quality,
    report_event_dataset_quality,
    report_feature_summary,
    report_grid_count_coverage,
    report_top_risk_cells,
)
from urbanriskkit.validation import (
    validate_city_config,
    validate_dataset,
    validate_required_columns,
)


def run_download(config_path: str | Path, overwrite: bool = False) -> None:
    """
    Download all datasets declared in the city configuration.
    """
    config = load_city_config(config_path)

    boundary_config = config.get("boundary")
    if boundary_config is not None:
        print("Downloading boundary")
        download_dataset(boundary_config, overwrite=overwrite)

    for dataset_name, dataset_config in config["datasets"].items():
        print(f"Downloading dataset: {dataset_name}")
        download_dataset(dataset_config, overwrite=overwrite)

    weather_config = config.get("weather", {}).get("daily_summaries")
    if weather_config is not None:
        print("Downloading weather dataset")
        download_dataset(weather_config, overwrite=overwrite)


def run_normalization_test(config_path: str | Path) -> None:
    """
    Load, normalize, and validate all configured datasets.
    """
    config = load_city_config(config_path)

    for dataset_name, dataset_config in config["datasets"].items():
        print(f"\nProcessing dataset: {dataset_name}")

        gdf = load_dataset(dataset_config)
        print(f"Loaded rows: {len(gdf):,}")
        print(f"Original columns: {list(gdf.columns)}")
        print(f"Original CRS: {getattr(gdf, 'crs', None)}")

        gdf = normalize_dataset(gdf, dataset_config)
        validate_dataset(gdf, dataset_config["schema"])

        print(f"Validated schema: {dataset_config['schema']}")
        print(f"Normalized columns: {list(gdf.columns)}")


def run_process_intermediate(config_path: str | Path) -> None:
    """
    Normalize, validate, reproject, and save all configured datasets.
    """
    config = load_city_config(config_path)

    analysis_crs = config["analysis_crs"]
    bounds = config.get("bounds")

    output_path = get_pipeline_path(
        config,
        "intermediate_gpkg",
        "data_intermediate/san_francisco/sf_drainage_intermediate.gpkg",
    )

    for dataset_name, dataset_config in config["datasets"].items():
        print(f"\nProcessing dataset: {dataset_name}")

        gdf = load_dataset(dataset_config)
        gdf = normalize_dataset(gdf, dataset_config)

        validate_required_columns(gdf, dataset_config["schema"])

        before_count = len(gdf)

        gdf = prepare_geodataframe(
            gdf,
            source_crs=dataset_config["geometry"].get(
                "crs",
                config["default_crs"],
            ),
            analysis_crs=analysis_crs,
            bounds=bounds,
        )

        validate_dataset(gdf, dataset_config["schema"])

        after_count = len(gdf)
        removed_count = before_count - after_count

        save_gpkg(
            gdf,
            output_path=output_path,
            layer=dataset_name,
        )

        print(f"Rows before spatial cleaning: {before_count:,}")
        print(f"Rows after spatial cleaning: {after_count:,}")
        print(f"Removed invalid/out-of-bounds geometries: {removed_count:,}")
        print(f"Saved layer: {dataset_name}")
        print(f"CRS: {gdf.crs}")


def run_build_grid(config_path: str | Path) -> None:
    """
    Build, enrich, validate, and save the configured risk grid.
    """
    config = load_city_config(config_path)
    validate_city_config(config)

    pipeline_config = get_pipeline_config(config)
    cell_size = pipeline_config.get("cell_size", 500)
    event_date_column = pipeline_config.get("event_date_column", "event_date")

    analysis_crs = config["analysis_crs"]

    intermediate_path = get_pipeline_path(
        config,
        "intermediate_gpkg",
        "data_intermediate/san_francisco/sf_drainage_intermediate.gpkg",
    )
    output_path = get_pipeline_path(
        config,
        "processed_gpkg",
        "data_processed/san_francisco/sf_drainage_risk_grid.gpkg",
    )
    risk_grid_layer = get_pipeline_layer(config, "risk_grid_layer", "risk_grid")

    asset_layer = get_dataset_name(config, "assets", required=False)
    event_layer = get_dataset_name(config, "events")

    assets = (
        gpd.read_file(intermediate_path, layer=asset_layer)
        if asset_layer is not None
        else None
    )
    events = gpd.read_file(intermediate_path, layer=event_layer)
    boundary = load_city_boundary(config)

    report_event_dataset_quality(events)
    if assets is not None:
        report_asset_dataset_quality(assets)

    risk_grid = build_risk_grid(
        events=events,
        assets=assets,
        boundary=boundary,
        analysis_crs=analysis_crs,
        cell_size=cell_size,
    )

    report_grid_count_coverage(
        grid=risk_grid,
        points=events,
        count_column="event_count",
        label=event_layer,
    )

    if assets is not None and asset_layer is not None:
        report_grid_count_coverage(
            grid=risk_grid,
            points=assets,
            count_column="asset_count",
            label=asset_layer,
        )

    risk_grid = build_grid_features(
        grid=risk_grid,
        events=events,
        event_date_column=event_date_column,
    )

    report_feature_summary(risk_grid)
    report_top_risk_cells(risk_grid, top_n=10)

    save_gpkg(
        risk_grid,
        output_path=output_path,
        layer=risk_grid_layer,
    )

    print(f"Saved risk grid: {output_path}")
    print(f"Saved layer: {risk_grid_layer}")
    print(f"Grid cells: {len(risk_grid):,}")
    print(f"CRS: {risk_grid.crs}")


def load_city_boundary(config: dict) -> gpd.GeoDataFrame:
    """
    Load and filter the configured city boundary.
    """
    boundary_config = config["boundary"]

    boundary = load_dataset(boundary_config)

    filter_config = boundary_config.get("filter")
    if filter_config is not None:
        column = filter_config["column"]
        value = filter_config["value"]

        boundary = boundary.loc[
            boundary[column].astype(str).str.lower() == str(value).lower()
        ].copy()

    if boundary.empty:
        raise ValueError("City boundary filter returned no rows.")

    boundary = build_geometry(boundary, boundary_config["geometry"])
    validate_dataset(boundary, boundary_config.get("schema", "boundary"))

    return boundary


def run_temporal_baseline_evaluation(config_path: str | Path) -> None:
    """
    Evaluate whether the baseline risk score captures future events.
    """
    config = load_city_config(config_path)
    validate_city_config(config)

    analysis_crs = config["analysis_crs"]

    pipeline_config = get_pipeline_config(config)
    cell_size = pipeline_config.get("cell_size", 500)
    event_date_column = pipeline_config.get("event_date_column", "event_date")
    future_window_months = pipeline_config.get("future_window_months", 12)

    intermediate_path = get_pipeline_path(
        config,
        "intermediate_gpkg",
        "data_intermediate/san_francisco/sf_drainage_intermediate.gpkg",
    )

    temporal_grid_output_path = get_pipeline_path(
        config,
        "temporal_baseline_gpkg",
        "data_processed/san_francisco/sf_temporal_baseline_evaluation.gpkg",
    )

    temporal_csv_output_path = get_pipeline_path(
        config,
        "temporal_baseline_csv",
        "outputs/reports/temporal_baseline_evaluation.csv",
    )

    main_cutoff_date = pipeline_config.get(
        "temporal_baseline_main_cutoff",
        "2022-12-31",
    )

    cutoff_dates = pipeline_config.get(
        "temporal_baseline_cutoffs",
        [
            "2019-12-31",
            "2020-12-31",
            "2021-12-31",
            "2022-12-31",
        ],
    )

    asset_layer = get_dataset_name(config, "assets", required=False)
    event_layer = get_dataset_name(config, "events")

    assets = (
        gpd.read_file(intermediate_path, layer=asset_layer)
        if asset_layer is not None
        else None
    )
    events = gpd.read_file(intermediate_path, layer=event_layer)
    boundary = load_city_boundary(config)

    evaluated_grid, main_evaluation_table = evaluate_baseline_temporal_split(
        events=events,
        assets=assets,
        boundary=boundary,
        analysis_crs=analysis_crs,
        cutoff_date=main_cutoff_date,
        event_date_column=event_date_column,
        cell_size=cell_size,
        future_window_months=future_window_months,
    )

    main_cutoff = pd.Timestamp(main_cutoff_date)
    main_cutoff_evaluation = main_evaluation_table.copy()
    main_cutoff_evaluation["cutoff_date"] = main_cutoff
    main_cutoff_evaluation["future_window_months"] = future_window_months

    remaining_cutoffs = [
        cutoff_date
        for cutoff_date in cutoff_dates
        if pd.Timestamp(cutoff_date) != main_cutoff
    ]
    evaluation_tables = [main_cutoff_evaluation]
    if remaining_cutoffs:
        evaluation_tables.append(
            evaluate_baseline_multiple_cutoffs(
                events=events,
                assets=assets,
                boundary=boundary,
                analysis_crs=analysis_crs,
                cutoff_dates=remaining_cutoffs,
                event_date_column=event_date_column,
                cell_size=cell_size,
                future_window_months=future_window_months,
            )
        )
    multiple_cutoff_evaluation = pd.concat(evaluation_tables, ignore_index=True)

    save_gpkg(
        evaluated_grid,
        output_path=temporal_grid_output_path,
        layer=get_pipeline_layer(
            config,
            "temporal_baseline_layer",
            "temporal_baseline_grid",
        ),
    )

    temporal_csv_output_path.parent.mkdir(parents=True, exist_ok=True)
    multiple_cutoff_evaluation.to_csv(
        temporal_csv_output_path,
        index=False,
    )

    print("\nMain temporal baseline evaluation")
    print(f"Main cutoff date: {main_cutoff_date}")
    print(main_evaluation_table)

    print("\nMultiple cutoff temporal baseline evaluation")
    print(multiple_cutoff_evaluation)

    print(f"\nSaved temporal baseline grid: {temporal_grid_output_path}")
    print(f"Saved temporal baseline CSV: {temporal_csv_output_path}")


def run_build_supervised_table(config_path: str | Path) -> None:
    """
    Build and save a supervised grid-level dataset for ML modeling.
    """
    config = load_city_config(config_path)
    validate_city_config(config)

    analysis_crs = config["analysis_crs"]

    pipeline_config = get_pipeline_config(config)
    cell_size = pipeline_config.get("cell_size", 500)
    event_date_column = pipeline_config.get("event_date_column", "event_date")
    future_window_months = pipeline_config.get("future_window_months", 12)

    intermediate_path = get_pipeline_path(
        config,
        "intermediate_gpkg",
        "data_intermediate/san_francisco/sf_drainage_intermediate.gpkg",
    )

    supervised_gpkg_output_path = get_pipeline_path(
        config,
        "supervised_gpkg",
        "data_processed/san_francisco/sf_supervised_grid_table.gpkg",
    )

    supervised_csv_output_path = get_pipeline_path(
        config,
        "supervised_csv",
        "outputs/reports/sf_supervised_grid_table.csv",
    )

    cutoff_dates = pipeline_config.get(
        "supervised_cutoffs",
        [
            "2018-12-31",
            "2019-12-31",
            "2020-12-31",
            "2021-12-31",
            "2022-12-31",
        ],
    )

    asset_layer = get_dataset_name(config, "assets")
    event_layer = get_dataset_name(config, "events")

    assets = gpd.read_file(intermediate_path, layer=asset_layer)
    events = gpd.read_file(intermediate_path, layer=event_layer)
    boundary = load_city_boundary(config)

    supervised_grid = build_supervised_grid_table(
        events=events,
        assets=assets,
        boundary=boundary,
        analysis_crs=analysis_crs,
        cutoff_dates=cutoff_dates,
        event_date_column=event_date_column,
        cell_size=cell_size,
        future_window_months=future_window_months,
    )

    ml_table = make_ml_table(
        supervised_grid=supervised_grid,
        drop_geometry=True,
    )

    save_gpkg(
        supervised_grid,
        output_path=supervised_gpkg_output_path,
        layer=get_pipeline_layer(config, "supervised_layer", "supervised_grid_table"),
    )

    supervised_csv_output_path.parent.mkdir(parents=True, exist_ok=True)
    ml_table.to_csv(supervised_csv_output_path, index=False)

    print("\nSupervised table QA")
    print(f"Rows: {len(ml_table):,}")
    print(f"Columns: {len(ml_table.columns):,}")
    print(f"Cutoffs: {ml_table['cutoff_date'].nunique():,}")
    print(f"Grid cells per cutoff: {ml_table.groupby('cutoff_date')['grid_id'].nunique()}")

    print("\nTarget summary")
    print(ml_table["future_event_count"].describe())
    print("\nFuture event flag")
    print(ml_table["future_event_flag"].value_counts(dropna=False))
    print("\nFuture high event flag")
    print(ml_table["future_high_event_flag"].value_counts(dropna=False))

    print(f"\nSaved supervised GeoPackage: {supervised_gpkg_output_path}")
    print(f"Saved supervised CSV: {supervised_csv_output_path}")


def run_temporal_ml_evaluation(config_path: str | Path) -> None:
    """
    Deprecated exploratory ML evaluation.

    Prefer supervised temporal holdout or monthly ablation experiments.
    """
    config = load_city_config(config_path)
    validate_city_config(config)

    analysis_crs = config["analysis_crs"]

    pipeline_config = get_pipeline_config(config)
    cell_size = pipeline_config.get("cell_size", 500)
    future_window_months = pipeline_config.get("future_window_months", 12)
    event_date_column = pipeline_config.get("event_date_column", "event_date")
    cutoff_date = pipeline_config.get("temporal_ml_cutoff", "2022-12-31")

    intermediate_path = get_pipeline_path(
        config,
        "intermediate_gpkg",
        "data_intermediate/san_francisco/sf_drainage_intermediate.gpkg",
    )

    asset_layer = get_dataset_name(config, "assets")
    event_layer = get_dataset_name(config, "events")

    assets = gpd.read_file(intermediate_path, layer=asset_layer)
    events = gpd.read_file(intermediate_path, layer=event_layer)
    boundary = load_city_boundary(config)

    classification_grid, classification_metrics = run_temporal_ml_classification(
        events=events,
        assets=assets,
        boundary=boundary,
        analysis_crs=analysis_crs,
        cutoff_date=cutoff_date,
        event_date_column=event_date_column,
        cell_size=cell_size,
        future_window_months=future_window_months,
        target_column="future_high_event_flag",
    )

    regression_grid, regression_metrics = run_temporal_ml_count_regression(
        events=events,
        assets=assets,
        boundary=boundary,
        analysis_crs=analysis_crs,
        cutoff_date=cutoff_date,
        event_date_column=event_date_column,
        cell_size=cell_size,
        future_window_months=future_window_months,
    )

    classification_output_path = get_pipeline_path(
        config,
        "temporal_ml_classification_gpkg",
        "data_processed/san_francisco/sf_temporal_ml_classification.gpkg",
    )

    regression_output_path = get_pipeline_path(
        config,
        "temporal_ml_regression_gpkg",
        "data_processed/san_francisco/sf_temporal_ml_regression.gpkg",
    )

    classification_metrics_output_path = get_pipeline_path(
        config,
        "temporal_ml_classification_csv",
        "outputs/reports/san_francisco/temporal_ml_classification_metrics.csv",
    )

    regression_metrics_output_path = get_pipeline_path(
        config,
        "temporal_ml_regression_csv",
        "outputs/reports/san_francisco/temporal_ml_regression_metrics.csv",
    )

    classification_metrics_output_path.parent.mkdir(parents=True, exist_ok=True)
    regression_metrics_output_path.parent.mkdir(parents=True, exist_ok=True)

    save_gpkg(
        classification_grid,
        output_path=classification_output_path,
        layer=get_pipeline_layer(
            config,
            "temporal_ml_classification_layer",
            "temporal_ml_classification_grid",
        ),
    )

    save_gpkg(
        regression_grid,
        output_path=regression_output_path,
        layer=get_pipeline_layer(
            config,
            "temporal_ml_regression_layer",
            "temporal_ml_regression_grid",
        ),
    )

    classification_metrics.to_csv(
        classification_metrics_output_path,
        index=False,
    )

    regression_metrics.to_csv(
        regression_metrics_output_path,
        index=False,
    )

    print(f"\nSaved temporal ML classification grid: {classification_output_path}")
    print(f"Saved temporal ML regression grid: {regression_output_path}")
    print(f"Saved classification metrics: {classification_metrics_output_path}")
    print(f"Saved regression metrics: {regression_metrics_output_path}")


def run_core_pipeline(config_path: str | Path, overwrite: bool = False) -> None:
    """
    Run the core UrbanRiskKit risk pipeline.

    Core includes download, normalization, risk grid construction, and temporal
    baseline evaluation. Optional weather, auxiliary events, and ablation
    experiments live under urbanriskkit.experimental.
    """
    config = load_city_config(config_path)
    validate_city_config(config)

    run_download(config_path, overwrite=overwrite)
    run_process_intermediate(config_path)
    run_build_grid(config_path)
    run_temporal_baseline_evaluation(config_path)
