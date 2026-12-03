from __future__ import annotations

from collections import Counter
from pathlib import Path

import geopandas as gpd
import pandas as pd

from urbaneventkit.experimental.model_experiments import (
    run_monthly_temporal_holdout_classification,
    run_monthly_temporal_holdout_count_regression,
)
from urbaneventkit.export import save_gpkg, save_csv
from urbaneventkit.modeling import (
    build_month_end_cutoffs,
    build_supervised_grid_table_for_cutoff,
    run_supervised_temporal_holdout_classification,
    run_supervised_temporal_holdout_count_regression,
)
from urbaneventkit.pipeline_config import (
    get_pipeline_config,
    get_pipeline_layer,
    get_pipeline_path,
    load_city_config,
)
from urbaneventkit.pipelines.core import load_city_boundary
from urbaneventkit.pipelines.spatial_events import load_role_layers
from urbaneventkit.weather import (
    add_weather_features_to_supervised_table,
    build_weather_features_by_cutoff,
    load_daily_weather,
)
from urbaneventkit.validation import validate_city_config


def _default_path(config: dict, category: str, filename: str) -> str:
    return f"{category}/{config.get('city', 'city')}/{filename}"


def run_add_weather_to_supervised_table(config_path: str | Path) -> None:
    """
    Add city-level weather features to the supervised grid table.
    """
    config = load_city_config(config_path)
    validate_city_config(config)

    pipeline_config = get_pipeline_config(config)
    weather_config = config.get("weather", {}).get("daily_summaries")

    supervised_gpkg_input_path = get_pipeline_path(
        config,
        "supervised_gpkg",
        _default_path(config, "data_processed", "supervised_grid_table.gpkg"),
    )

    weather_supervised_gpkg_output_path = get_pipeline_path(
        config,
        "weather_supervised_gpkg",
        _default_path(config, "data_processed", "supervised_grid_table_weather.gpkg"),
    )

    weather_supervised_csv_output_path = get_pipeline_path(
        config,
        "weather_supervised_csv",
        _default_path(config, "outputs/reports", "supervised_grid_table_weather.csv"),
    )

    supervised_grid = gpd.read_file(
        supervised_gpkg_input_path,
        layer=get_pipeline_layer(config, "supervised_layer", "supervised_grid_table"),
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
        layer=get_pipeline_layer(
            config,
            "weather_supervised_layer",
            "supervised_grid_table_weather",
        ),
    )

    weather_supervised_csv_output_path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    save_csv(pd.DataFrame(supervised_grid_weather.drop(columns='geometry')), weather_supervised_csv_output_path, index=False)

    print("\nWeather supervised table QA")
    print(f"Rows: {len(supervised_grid_weather):,}")
    print(f"Columns: {len(supervised_grid_weather.columns):,}")
    print(f"Cutoffs: {supervised_grid_weather['cutoff_date'].nunique():,}")

    weather_columns = _weather_feature_columns(supervised_grid_weather)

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


def run_temporal_holdout_evaluation(config_path: str | Path) -> None:
    """
    Train ML models on earlier cutoffs and evaluate on a later temporal holdout.
    """
    config = load_city_config(config_path)
    validate_city_config(config)

    pipeline_config = get_pipeline_config(config)

    supervised_gpkg_path = get_pipeline_path(
        config,
        "weather_supervised_gpkg",
        _default_path(config, "data_processed", "supervised_grid_table_weather.gpkg"),
    )

    classification_output_path = get_pipeline_path(
        config,
        "temporal_holdout_classification_gpkg",
        _default_path(config, "data_processed", "temporal_holdout_classification.gpkg"),
    )

    regression_output_path = get_pipeline_path(
        config,
        "temporal_holdout_regression_gpkg",
        _default_path(config, "data_processed", "temporal_holdout_regression.gpkg"),
    )

    classification_metrics_output_path = get_pipeline_path(
        config,
        "temporal_holdout_classification_csv",
        _default_path(config, "outputs/reports", "temporal_holdout_classification_metrics.csv"),
    )

    regression_metrics_output_path = get_pipeline_path(
        config,
        "temporal_holdout_regression_csv",
        _default_path(config, "outputs/reports", "temporal_holdout_regression_metrics.csv"),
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
        layer=get_pipeline_layer(
            config,
            "weather_supervised_layer",
            "supervised_grid_table_weather",
        ),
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
        layer=get_pipeline_layer(
            config,
            "temporal_holdout_classification_layer",
            "temporal_holdout_classification_grid",
        ),
    )

    save_gpkg(
        regression_grid,
        output_path=regression_output_path,
        layer=get_pipeline_layer(
            config,
            "temporal_holdout_regression_layer",
            "temporal_holdout_regression_grid",
        ),
    )

    classification_metrics_output_path.parent.mkdir(parents=True, exist_ok=True)
    regression_metrics_output_path.parent.mkdir(parents=True, exist_ok=True)

    save_csv(classification_metrics, classification_metrics_output_path, index=False)

    save_csv(regression_metrics, regression_metrics_output_path, index=False)

    print(f"\nSaved temporal holdout classification grid: {classification_output_path}")
    print(f"Saved temporal holdout regression grid: {regression_output_path}")
    print(f"Saved temporal holdout classification metrics: {classification_metrics_output_path}")
    print(f"Saved temporal holdout regression metrics: {regression_metrics_output_path}")


def run_build_monthly_supervised_table(config_path: str | Path, options: dict | None = None) -> None:
    """
    Build a monthly supervised grid table with optional weather/auxiliary features.
    """
    config = load_city_config(config_path)
    validate_city_config(config)

    pipeline_config = get_pipeline_config(config)
    pipeline_config = {**pipeline_config, **(options or {})}
    weather_config = config.get("weather", {}).get("daily_summaries")

    intermediate_gpkg = get_pipeline_path(
        config,
        "intermediate_gpkg",
        _default_path(config, "data_intermediate", "intermediate.gpkg"),
    )

    monthly_supervised_gpkg = get_pipeline_path(
        config,
        "monthly_supervised_gpkg",
        _default_path(config, "data_processed", "monthly_supervised_grid_table.gpkg"),
    )

    monthly_supervised_csv = get_pipeline_path(
        config,
        "monthly_supervised_csv",
        _default_path(config, "outputs/reports", "monthly_supervised_grid_table.csv"),
    )

    analysis_crs = config["analysis_crs"]
    cell_size = pipeline_config.get("cell_size", 500)

    event_date_column = pipeline_config.get(
        "event_date_column",
        "event_date",
    )

    events, event_layers = load_role_layers(config, intermediate_gpkg, "events")
    if events is None:
        raise RuntimeError("The required events role did not load any datasets.")
    from urbaneventkit.experimental.source_features import load_sources, source_specs, add_source_features
    configured_sources = source_specs(config)
    source_frames = load_sources(config, intermediate_gpkg)
    source_registry = {}

    print("\nMonthly feature sources")
    print(f"Events: {', '.join(event_layers)}")
    print(f"Registered point sources: {', '.join(configured_sources) or 'none'}")
    print(f"Weather: {'configured' if weather_config is not None else 'not configured (omitted)'}")

    boundary = load_city_boundary(config)

    events[event_date_column] = pd.to_datetime(
        events[event_date_column],
        errors="coerce",
    )

    from urbaneventkit.temporal import resolve_monthly_parameters, temporal_report_path, warn_temporal_coverage
    from urbaneventkit.manifests import atomic_json
    effective, cutoff_dates, coverage = resolve_monthly_parameters(events[event_date_column], pipeline_config)
    future_window_months = effective["monthly_future_window_months"]
    warn_temporal_coverage(events[event_date_column])

    weather_features = None
    if weather_config is not None:
        weather = load_daily_weather(weather_config)
        weather_features = build_weather_features_by_cutoff(
            weather=weather,
            cutoff_dates=cutoff_dates,
        )

    supervised_tables = []
    coverage_records = []

    for cutoff_date in cutoff_dates:
        print(f"\nBuilding monthly supervised table for cutoff: {cutoff_date.date()}")
        print(f"Future window months: {future_window_months}")

        monthly_grid = build_supervised_grid_table_for_cutoff(
            events=events,
            assets=None,
            boundary=boundary,
            analysis_crs=analysis_crs,
            cell_size=cell_size,
            cutoff_date=cutoff_date,
            event_date_column=event_date_column,
            future_window_months=future_window_months,
        )

        for source, spec in configured_sources.items():
            monthly_grid, features = add_source_features(
                monthly_grid, source_frames[source], source, spec, cutoff_date,
                coverage_records=coverage_records)
            source_registry.update(features)
        supervised_tables.append(monthly_grid)

    monthly_supervised = pd.concat(
        supervised_tables,
        ignore_index=True,
    )

    if weather_features is not None:
        monthly_supervised = add_weather_features_to_supervised_table(
            supervised_table=monthly_supervised,
            weather_features=weather_features,
        )

    monthly_supervised = _add_monthly_calendar_features(
        monthly_supervised,
        wet_season_months=pipeline_config.get(
            "wet_season_months",
            [11, 12, 1, 2, 3, 4],
        ),
    )

    monthly_supervised = gpd.GeoDataFrame(
        monthly_supervised,
        geometry="geometry",
        crs=analysis_crs,
    )

    from urbaneventkit.experimental.source_features import base_registry, add_interactions
    registry = {**base_registry(monthly_supervised), **source_registry}
    if weather_features is not None:
        registry.update({c: {"sources": ["weather"], "operation": "weather_summary"}
                         for c in weather_features if c != "cutoff_date" and c not in registry})
    monthly_supervised, registry = add_interactions(
        monthly_supervised, registry, pipeline_config.get("feature_interactions", []))

    affected = Counter((item["source"], item["status"], item["applied_action"])
                       for item in coverage_records if item["applied_action"])
    for (source, status, action), count in sorted(affected.items()):
        print(f"WARNING: temporal coverage for source {source} is {status} in {count} "
              f"cutoff/window combinations below the requirement (action: {action}). "
              "See monthly_parameters.json for details.")
    atomic_json(temporal_report_path(config), {"effective_parameters": effective, "coverage": coverage,
                "cutoffs": [str(c.date()) for c in cutoff_dates], "source_window_coverage": coverage_records})
    save_gpkg(
        monthly_supervised,
        output_path=monthly_supervised_gpkg,
        layer=get_pipeline_layer(
            config,
            "monthly_supervised_layer",
            "monthly_supervised_grid_table_weather",
        ),
    )

    monthly_supervised_csv.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    save_csv(pd.DataFrame(monthly_supervised.drop(columns='geometry')), monthly_supervised_csv, index=False)
    from urbaneventkit.experimental.source_features import registry_path
    from urbaneventkit.manifests import identity
    atomic_json(registry_path(config), {
        "version": 1, "features": registry, "sources": configured_sources,
        "interactions": pipeline_config.get("feature_interactions", []),
        "table_identity": identity(monthly_supervised_gpkg),
        "availability_policy": "Declared unknown dates excluded; undeclared assets treated as static.",
    })


    print("\nMonthly weather supervised table QA")
    print(f"Rows: {len(monthly_supervised):,}")
    print(f"Columns: {len(monthly_supervised.columns):,}")
    print(f"Cutoffs: {monthly_supervised['cutoff_date'].nunique():,}")
    print("Grid cells per cutoff:")
    print(monthly_supervised.groupby("cutoff_date")["grid_id"].nunique())

    print("\nTarget summary")
    print(monthly_supervised["future_event_count"].describe())

    print("\nFuture event flag")
    print(monthly_supervised["future_event_flag"].value_counts())

    print("\nFuture high event flag")
    print(monthly_supervised["future_high_event_flag"].value_counts())

    weather_columns = _weather_feature_columns(monthly_supervised)
    if weather_columns:
        print("\nWeather summary by cutoff")
        print(
            monthly_supervised[
                ["cutoff_date_str"] + weather_columns
            ]
            .drop_duplicates("cutoff_date_str")
            .sort_values("cutoff_date_str")
            .head(15)
        )
    else:
        print("\nWeather features: not configured (omitted)")

    print(f"\nSaved monthly supervised GeoPackage: {monthly_supervised_gpkg}")
    print(f"Saved monthly supervised CSV: {monthly_supervised_csv}")


def run_monthly_temporal_holdout_evaluation(config_path: str | Path, options: dict | None = None) -> None:
    """
    Run temporal holdout evaluation using the monthly supervised weather table.
    """
    config = load_city_config(config_path)
    validate_city_config(config)
    pipeline_config = get_pipeline_config(config)

    monthly_supervised_gpkg = get_pipeline_path(
        config,
        "monthly_supervised_gpkg",
        _default_path(config, "data_processed", "monthly_supervised_grid_table.gpkg"),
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

    classification_output_path = get_pipeline_path(
        config,
        "monthly_temporal_holdout_classification_gpkg",
        _default_path(config, "data_processed", "monthly_temporal_holdout_classification.gpkg"),
    )

    regression_output_path = get_pipeline_path(
        config,
        "monthly_temporal_holdout_regression_gpkg",
        _default_path(config, "data_processed", "monthly_temporal_holdout_regression.gpkg"),
    )

    classification_metrics_path = get_pipeline_path(
        config,
        "monthly_temporal_holdout_classification_metrics_csv",
        _default_path(config, "outputs/reports", "monthly_temporal_holdout_classification_metrics.csv"),
    )

    regression_metrics_path = get_pipeline_path(
        config,
        "monthly_temporal_holdout_regression_metrics_csv",
        _default_path(config, "outputs/reports", "monthly_temporal_holdout_regression_metrics.csv"),
    )

    monthly_supervised = gpd.read_file(
        monthly_supervised_gpkg,
        layer=get_pipeline_layer(
            config,
            "monthly_supervised_layer",
            "monthly_supervised_grid_table_weather",
        ),
    )

    from urbaneventkit.temporal import temporal_report_path
    import json
    report_path = temporal_report_path(config)
    stored = json.loads(report_path.read_text(encoding="utf-8"))["effective_parameters"] if report_path.exists() else {}
    effective = {**stored, **pipeline_config, **(options or {})}
    train_end_date = effective.get("monthly_train_end")
    test_year = effective.get("monthly_test_year")
    if train_end_date is None or test_year is None:
        raise ValueError("Rebuild monthly table to propose and record temporal holdout parameters.")
    print(f"Effective monthly evaluation parameters: {effective}")
    from urbaneventkit.experimental.source_features import read_registry
    registry = read_registry(config, monthly_supervised)
    feature_columns = list(registry)
    coverage_masked_columns = frozenset(column for column, info in registry.items() if info.get("coverage_masked"))
    classification_grid, classification_metrics = (
        run_monthly_temporal_holdout_classification(
            supervised_table=monthly_supervised,
            train_end_date=train_end_date,
            test_year=test_year,
            feature_columns=feature_columns,
            coverage_masked_columns=coverage_masked_columns,
        )
    )

    regression_grid, regression_metrics = (
        run_monthly_temporal_holdout_count_regression(
            supervised_table=monthly_supervised,
            train_end_date=train_end_date,
            test_year=test_year,
            feature_columns=feature_columns,
            coverage_masked_columns=coverage_masked_columns,
        )
    )

    from urbaneventkit.modeling import monthly_model_ranking_report
    from urbaneventkit.pipeline_config import metrics_by_cutoff_path
    for grid, metrics, summary_path in ((classification_grid, classification_metrics, classification_metrics_path),
                                        (regression_grid, regression_metrics, regression_metrics_path)):
        save_csv(monthly_model_ranking_report(grid, metrics), metrics_by_cutoff_path(summary_path), index=False)
    from urbaneventkit.modeling import evaluate_prioritization_benchmarks
    benchmarks = evaluate_prioritization_benchmarks(classification_grid)
    benchmark_path = classification_metrics_path.with_name("monthly_prioritization_benchmarks.csv")
    benchmark_path.parent.mkdir(parents=True, exist_ok=True)
    save_csv(benchmarks, benchmark_path, index=False)
    save_gpkg(
        classification_grid,
        output_path=classification_output_path,
        layer=get_pipeline_layer(
            config,
            "monthly_temporal_holdout_classification_layer",
            "monthly_temporal_holdout_classification",
        ),
    )

    save_gpkg(
        regression_grid,
        output_path=regression_output_path,
        layer=get_pipeline_layer(
            config,
            "monthly_temporal_holdout_regression_layer",
            "monthly_temporal_holdout_regression",
        ),
    )

    classification_metrics_path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    regression_metrics_path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    save_csv(classification_metrics, classification_metrics_path, index=False)

    save_csv(regression_metrics, regression_metrics_path, index=False)

    print(f"\nSaved monthly temporal holdout classification grid: {classification_output_path}")
    print(f"Saved monthly temporal holdout regression grid: {regression_output_path}")
    print(f"Saved monthly temporal holdout classification metrics: {classification_metrics_path}")
    print(f"Saved monthly temporal holdout regression metrics: {regression_metrics_path}")


def run_monthly_experimental_pipeline(config_path: str | Path) -> None:
    """
    Run the optional monthly weather/auxiliary experiment pipeline.
    """
    from urbaneventkit.workflows import run_workflow_step, plan_workflow
    for step in plan_workflow(config_path, ["monthly_evaluation"]):
        run_workflow_step(step, config_path)


def _add_monthly_calendar_features(
    table: pd.DataFrame,
    wet_season_months: list[int],
) -> pd.DataFrame:
    table = table.copy()

    table["cutoff_date"] = pd.to_datetime(
        table["cutoff_date"],
        errors="coerce",
    )

    table["cutoff_date_str"] = table["cutoff_date"].dt.strftime("%Y-%m-%d")
    table["cutoff_year"] = table["cutoff_date"].dt.year
    table["cutoff_month"] = table["cutoff_date"].dt.month
    table["cutoff_quarter"] = table["cutoff_date"].dt.quarter
    table["is_wet_season"] = table["cutoff_month"].isin(wet_season_months).astype(int)
    table["is_dry_season"] = 1 - table["is_wet_season"]

    return table


def _weather_feature_columns(table: pd.DataFrame) -> list[str]:
    return [
        column for column in table.columns
        if column.startswith("precip_")
        or column.startswith("rain_")
        or column.startswith("max_precip_")
        or column.startswith("days_since_last_precip")
        or column.startswith("days_since_last_heavy_precip")
        or column.startswith("tmax_")
        or column.startswith("tmin_")
        or column.startswith("tavg_")
        or column.startswith("fog_")
        or column.startswith("thunder_")
    ]
