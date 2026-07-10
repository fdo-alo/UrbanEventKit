from __future__ import annotations

from pathlib import Path

import yaml
import pandas as pd
import geopandas as gpd

from urbanriskkit.cleaning import normalize_dataset
from urbanriskkit.export import save_gpkg
from urbanriskkit.features import build_grid_features
from urbanriskkit.geo_cleaning import prepare_geodataframe
from urbanriskkit.io import download_dataset, load_dataset
from urbanriskkit.modeling import (evaluate_baseline_temporal_split, evaluate_baseline_multiple_cutoffs,
                                   build_supervised_grid_table, make_ml_table, run_temporal_ml_classification,
                                   run_temporal_ml_count_regression, run_supervised_temporal_holdout_classification,
                                   run_supervised_temporal_holdout_count_regression,)
from urbanriskkit.validation import validate_dataset
from urbanriskkit.grid import build_risk_grid
from urbanriskkit.qa import report_grid_count_coverage, report_feature_summary, report_top_risk_cells, \
    report_event_dataset_quality, report_asset_dataset_quality
from urbanriskkit.weather import build_weather_features_by_cutoff, add_weather_features_to_supervised_table, \
    load_daily_weather


def load_city_config(config_path: str | Path) -> dict:
    """
    Load a city datasets configuration file.
    """
    config_path = Path(config_path)

    with config_path.open("r", encoding="utf-8") as file:
        return yaml.safe_load(file)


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
        print(f"Original CRS: {gdf.crs}")

        gdf = normalize_dataset(gdf, dataset_config)
        validate_dataset(gdf, dataset_config["schema"])

        print(f"Validated schema: {dataset_config['schema']}")
        print(f"Normalized columns: {list(gdf.columns)}")


def run_process_intermediate(config_path: str | Path) -> None:
    """
    Normalize, validate, reproject, and save all configured datasets.
    """
    config = load_city_config(config_path)

    source_crs = config["default_crs"]
    analysis_crs = config["analysis_crs"]
    bounds = config.get("bounds")

    output_path = Path("data_intermediate/san_francisco/sf_drainage_intermediate.gpkg")

    for dataset_name, dataset_config in config["datasets"].items():
        print(f"\nProcessing dataset: {dataset_name}")

        gdf = load_dataset(dataset_config)
        gdf = normalize_dataset(gdf, dataset_config)
        validate_dataset(gdf, dataset_config["schema"])

        before_count = len(gdf)

        gdf = prepare_geodataframe(
            gdf,
            source_crs=source_crs,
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
    Build, enrich, validate, and save the drainage risk grid.
    """
    config = load_city_config(config_path)

    pipeline_config = config["pipeline"]
    cell_size = pipeline_config.get("cell_size", 500)

    analysis_crs = config["analysis_crs"]

    intermediate_path = Path(
        "data_intermediate/san_francisco/sf_drainage_intermediate.gpkg"
    )
    output_path = Path(
        "data_processed/san_francisco/sf_drainage_risk_grid.gpkg"
    )

    assets = gpd.read_file(intermediate_path, layer="stormwater_assets")
    events = gpd.read_file(intermediate_path, layer="sewer_311_events")
    boundary = load_city_boundary(config)

    report_event_dataset_quality(events)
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
        label="sewer_311_events",
    )

    report_grid_count_coverage(
        grid=risk_grid,
        points=assets,
        count_column="asset_count",
        label="stormwater_assets",
    )

    risk_grid = build_grid_features(
        grid=risk_grid,
        events=events,
        event_date_column="event_date",
    )

    report_feature_summary(risk_grid)
    report_top_risk_cells(risk_grid, top_n=10)

    save_gpkg(
        risk_grid,
        output_path=output_path,
        layer="risk_grid",
    )

    print(f"Saved risk grid: {output_path}")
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

    if boundary.crs is None:
        raise ValueError("City boundary is missing CRS.")

    if boundary.geometry.isna().any():
        raise ValueError("City boundary contains null geometries.")

    if boundary.geometry.is_empty.any():
        raise ValueError("City boundary contains empty geometries.")

    valid_geometry_types = {"Polygon", "MultiPolygon"}
    geometry_types = set(boundary.geometry.geom_type.unique())

    if not geometry_types.issubset(valid_geometry_types):
        raise ValueError(
            f"City boundary must be Polygon or MultiPolygon. "
            f"Found: {geometry_types}"
        )

    return boundary

def run_temporal_baseline_evaluation(config_path: str | Path) -> None:
    """
    Evaluate whether the baseline risk score captures future events
    in temporal holdout periods.
    """
    config = load_city_config(config_path)

    analysis_crs = config["analysis_crs"]

    pipeline_config = config.get("pipeline", {})
    cell_size = pipeline_config.get("cell_size", 500)
    event_date_column = pipeline_config.get("event_date_column", "event_date")
    future_window_months = pipeline_config.get("future_window_months", 12)

    intermediate_path = Path(
        pipeline_config.get(
            "intermediate_gpkg",
            "data_intermediate/san_francisco/sf_drainage_intermediate.gpkg",
        )
    )

    temporal_grid_output_path = Path(
        pipeline_config.get(
            "temporal_baseline_gpkg",
            "data_processed/san_francisco/sf_temporal_baseline_evaluation.gpkg",
        )
    )

    temporal_csv_output_path = Path(
        pipeline_config.get(
            "temporal_baseline_csv",
            "outputs/reports/temporal_baseline_evaluation.csv",
        )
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

    assets = gpd.read_file(intermediate_path, layer="stormwater_assets")
    events = gpd.read_file(intermediate_path, layer="sewer_311_events")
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

    multiple_cutoff_evaluation = evaluate_baseline_multiple_cutoffs(
        events=events,
        assets=assets,
        boundary=boundary,
        analysis_crs=analysis_crs,
        cutoff_dates=cutoff_dates,
        event_date_column=event_date_column,
        cell_size=cell_size,
        future_window_months=future_window_months,
    )

    save_gpkg(
        evaluated_grid,
        output_path=temporal_grid_output_path,
        layer="temporal_baseline_grid",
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

    analysis_crs = config["analysis_crs"]

    pipeline_config = config.get("pipeline", {})
    cell_size = pipeline_config.get("cell_size", 500)
    event_date_column = pipeline_config.get("event_date_column", "event_date")
    future_window_months = pipeline_config.get("future_window_months", 12)

    intermediate_path = Path(
        pipeline_config.get(
            "intermediate_gpkg",
            "data_intermediate/san_francisco/sf_drainage_intermediate.gpkg",
        )
    )

    supervised_gpkg_output_path = Path(
        pipeline_config.get(
            "supervised_gpkg",
            "data_processed/san_francisco/sf_supervised_grid_table.gpkg",
        )
    )

    supervised_csv_output_path = Path(
        pipeline_config.get(
            "supervised_csv",
            "outputs/reports/sf_supervised_grid_table.csv",
        )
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

    assets = gpd.read_file(intermediate_path, layer="stormwater_assets")
    events = gpd.read_file(intermediate_path, layer="sewer_311_events")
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
        layer="supervised_grid_table",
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
    Train and evaluate first-pass ML models for future event risk.
    """
    config = load_city_config(config_path)

    analysis_crs = config["analysis_crs"]

    pipeline_config = config.get("pipeline", {})
    cell_size = pipeline_config.get("cell_size", 500)
    future_window_months = pipeline_config.get("future_window_months", 12)

    intermediate_path = Path(
        pipeline_config.get(
            "intermediate_gpkg",
            "data_intermediate/san_francisco/sf_drainage_intermediate.gpkg",
        )
    )

    assets = gpd.read_file(intermediate_path, layer="stormwater_assets")
    events = gpd.read_file(intermediate_path, layer="sewer_311_events")
    boundary = load_city_boundary(config)

    classification_grid, classification_metrics = run_temporal_ml_classification(
        events=events,
        assets=assets,
        boundary=boundary,
        analysis_crs=analysis_crs,
        cutoff_date="2022-12-31",
        event_date_column="event_date",
        cell_size=cell_size,
        future_window_months=future_window_months,
        target_column="future_high_event_flag",
    )

    regression_grid, regression_metrics = run_temporal_ml_count_regression(
        events=events,
        assets=assets,
        boundary=boundary,
        analysis_crs=analysis_crs,
        cutoff_date="2022-12-31",
        event_date_column="event_date",
        cell_size=cell_size,
        future_window_months=future_window_months,
    )

    classification_output_path = Path(
        "data_processed/san_francisco/sf_temporal_ml_classification.gpkg"
    )

    regression_output_path = Path(
        "data_processed/san_francisco/sf_temporal_ml_regression.gpkg"
    )

    classification_metrics_output_path = Path(
        "outputs/reports/san_francisco/temporal_ml_classification_metrics.csv"
    )

    regression_metrics_output_path = Path(
        "outputs/reports/san_francisco/temporal_ml_regression_metrics.csv"
    )

    classification_metrics_output_path.parent.mkdir(parents=True, exist_ok=True)

    save_gpkg(
        classification_grid,
        output_path=classification_output_path,
        layer="temporal_ml_classification_grid",
    )

    save_gpkg(
        regression_grid,
        output_path=regression_output_path,
        layer="temporal_ml_regression_grid",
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


def run_temporal_holdout_evaluation(config_path: str | Path) -> None:
    """
    Train ML models on earlier cutoffs and evaluate on a later temporal holdout.
    """
    config = load_city_config(config_path)

    pipeline_config = config.get("pipeline", {})

    supervised_gpkg_path = Path(
        pipeline_config.get(
            "weather_supervised_gpkg",
            "data_processed/san_francisco/sf_supervised_grid_table_weather.gpkg",
        )
    )

    classification_output_path = Path(
        pipeline_config.get(
            "temporal_holdout_classification_gpkg",
            "data_processed/san_francisco/sf_temporal_holdout_classification.gpkg",
        )
    )

    regression_output_path = Path(
        pipeline_config.get(
            "temporal_holdout_regression_gpkg",
            "data_processed/san_francisco/sf_temporal_holdout_regression.gpkg",
        )
    )

    classification_metrics_output_path = Path(
        pipeline_config.get(
            "temporal_holdout_classification_csv",
            "outputs/reports/san_francisco/temporal_holdout_classification_metrics.csv",
        )
    )

    regression_metrics_output_path = Path(
        pipeline_config.get(
            "temporal_holdout_regression_csv",
            "outputs/reports/san_francisco/temporal_holdout_regression_metrics.csv",
        )
    )

    train_cutoff_dates = pipeline_config.get(
        "temporal_holdout_train_cutoffs",
        [
            "2018-12-31",
            "2019-12-31",
            "2020-12-31",
            "2021-12-31",
        ],
    )

    test_cutoff_date = pipeline_config.get(
        "temporal_holdout_test_cutoff",
        "2022-12-31",
    )

    supervised_table = gpd.read_file(
        supervised_gpkg_path,
        layer="supervised_grid_table_weather",
    )

    classification_grid, classification_metrics = (
        run_supervised_temporal_holdout_classification(
            supervised_table=supervised_table,
            train_cutoff_dates=train_cutoff_dates,
            test_cutoff_date=test_cutoff_date,
            target_column="future_high_event_flag",
            future_count_column="future_event_count",
        )
    )

    regression_grid, regression_metrics = (
        run_supervised_temporal_holdout_count_regression(
            supervised_table=supervised_table,
            train_cutoff_dates=train_cutoff_dates,
            test_cutoff_date=test_cutoff_date,
            target_count_column="future_event_count",
        )
    )

    save_gpkg(
        classification_grid,
        output_path=classification_output_path,
        layer="temporal_holdout_classification_grid",
    )

    save_gpkg(
        regression_grid,
        output_path=regression_output_path,
        layer="temporal_holdout_regression_grid",
    )

    classification_metrics_output_path.parent.mkdir(parents=True, exist_ok=True)
    regression_metrics_output_path.parent.mkdir(parents=True, exist_ok=True)

    classification_metrics.to_csv(
        classification_metrics_output_path,
        index=False,
    )

    regression_metrics.to_csv(
        regression_metrics_output_path,
        index=False,
    )

    print(f"\nSaved temporal holdout classification grid: {classification_output_path}")
    print(f"Saved temporal holdout regression grid: {regression_output_path}")
    print(f"Saved temporal holdout classification metrics: {classification_metrics_output_path}")
    print(f"Saved temporal holdout regression metrics: {regression_metrics_output_path}")

def run_add_weather_to_supervised_table(config_path: str | Path) -> None:
    """
    Add city-level weather features to the supervised grid table.
    """
    config = load_city_config(config_path)

    pipeline_config = config.get("pipeline", {})
    weather_config = config["weather"]["daily_summaries"]

    supervised_gpkg_input_path = Path(
        pipeline_config.get(
            "supervised_gpkg",
            "data_processed/san_francisco/sf_supervised_grid_table.gpkg",
        )
    )

    supervised_csv_input_path = Path(
        pipeline_config.get(
            "supervised_csv",
            "outputs/reports/sf_supervised_grid_table.csv",
        )
    )

    weather_supervised_gpkg_output_path = Path(
        pipeline_config.get(
            "weather_supervised_gpkg",
            "data_processed/san_francisco/sf_supervised_grid_table_weather.gpkg",
        )
    )

    weather_supervised_csv_output_path = Path(
        pipeline_config.get(
            "weather_supervised_csv",
            "outputs/reports/sf_supervised_grid_table_weather.csv",
        )
    )

    supervised_grid = gpd.read_file(
        supervised_gpkg_input_path,
        layer="supervised_grid_table",
    )

    weather = load_daily_weather(weather_config)

    cutoff_dates = (
        pd.to_datetime(supervised_grid["cutoff_date"], errors="coerce")
        .dropna()
        .drop_duplicates()
        .sort_values()
        .tolist()
    )

    weather_features = build_weather_features_by_cutoff(
        weather=weather,
        cutoff_dates=cutoff_dates,
    )

    supervised_grid_weather = add_weather_features_to_supervised_table(
        supervised_table=supervised_grid,
        weather_features=weather_features,
    )

    supervised_grid_weather["cutoff_date_str"] = (
        pd.to_datetime(supervised_grid_weather["cutoff_date"], errors="coerce")
        .dt.strftime("%Y-%m-%d")
    )

    supervised_grid_weather = gpd.GeoDataFrame(
        supervised_grid_weather,
        geometry="geometry",
        crs=supervised_grid.crs,
    )

    save_gpkg(
        supervised_grid_weather,
        output_path=weather_supervised_gpkg_output_path,
        layer="supervised_grid_table_weather",
    )

    weather_supervised_csv_output_path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    pd.DataFrame(
        supervised_grid_weather.drop(columns="geometry")
    ).to_csv(
        weather_supervised_csv_output_path,
        index=False,
    )

    print("\nWeather supervised table QA")
    print(f"Rows: {len(supervised_grid_weather):,}")
    print(f"Columns: {len(supervised_grid_weather.columns):,}")
    print(f"Cutoffs: {supervised_grid_weather['cutoff_date'].nunique():,}")

    weather_columns = [
        column for column in supervised_grid_weather.columns
        if column.startswith("precip_")
        or column.startswith("rain_")
        or column.startswith("days_since_last_precip")
        or column.startswith("days_since_last_heavy_precip")
        or column.startswith("tmax_")
        or column.startswith("tmin_")
        or column.startswith("tavg_")
        or column.startswith("fog_")
        or column.startswith("thunder_")
    ]

    print("\nWeather columns added")
    print(weather_columns)

    print("\nWeather feature summary by cutoff")
    print(
        supervised_grid_weather[
            ["cutoff_date"] + weather_columns
        ]
        .drop_duplicates("cutoff_date")
        .sort_values("cutoff_date")
    )

    print(f"\nSaved weather supervised GeoPackage: {weather_supervised_gpkg_output_path}")
    print(f"Saved weather supervised CSV: {weather_supervised_csv_output_path}")