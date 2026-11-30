"""Synthetic city settings and sources for tests that inspect a project."""

from pathlib import Path

import yaml

from urbanriskkit.workflows import WORKFLOW_STEPS


def city_config(city):
    """Build a standalone example for each supported feature profile."""
    with_assets = city == "with_assets"
    coordinates = {"type": "coordinate_columns", "longitude_column": "lon",
                   "latitude_column": "lat", "crs": "EPSG:4326"}
    datasets = {
        name: {"local_path": f"data_raw/{city}/{name}.csv", "format": "csv", "schema": "risk_events",
               "source_city": city, "source_dataset": name, "geometry": coordinates.copy(),
               "column_map": {"report_id": "event_id", "reported_at": "event_date", "kind": "event_type"},
               "date_columns": ["event_date"]}
        for name in ("reports_current", "reports_historical", "reports_archive")
    }
    if with_assets:
        datasets["assets"] = {"local_path": f"data_raw/{city}/assets.csv", "format": "csv", "schema": "asset_points",
                              "source_city": city, "source_dataset": "assets", "geometry": coordinates.copy()}
    config = {
        "city": city, "display_name": "City With Assets" if with_assets else "Events Only City",
        "default_crs": "EPSG:4326", "analysis_crs": "EPSG:32614",
        "boundary": {"schema": "boundary", "format": "geojson", "local_path": f"data_raw/{city}/boundary.geojson",
                     "geometry": {"type": "existing_geometry", "crs": "EPSG:4326"}},
        "datasets": datasets,
        "pipeline": {
            "feature_profile": "events_and_assets" if with_assets else "event_only",
            "dataset_roles": {"events": "reports_current", "assets": "assets" if with_assets else None},
            "cell_size": 500,
            "temporal_baseline_backtest": {"cutoff_start": "2022-12-31", "cutoff_end": "auto", "horizons_months": [1, 3]},
            "monthly_supervised_start": "2022-01-31", "monthly_supervised_end": "2024-12-31",
            "monthly_future_window_months": 1, "monthly_train_end": "2023-12-31", "monthly_test_year": 2024,
        },
    }
    if not with_assets:
        config["pipeline"]["enabled_workflows"] = [step for step in WORKFLOW_STEPS if step != "ablation"]
    return config


def write_city_fixtures(root: Path):
    """Write two configured cities and tiny local sources under a temporary root."""
    config_root = root / "config" / "cities"
    template = config_root / "_template" / "datasets.yaml"
    template.parent.mkdir(parents=True)
    template.write_text("city: city_slug\n", encoding="utf-8")
    for city in ("with_assets", "events_only"):
        config = city_config(city)
        path = config_root / city / "datasets.yaml"
        path.parent.mkdir(parents=True)
        path.write_text(yaml.safe_dump(config), encoding="utf-8")
        boundary = root / config["boundary"]["local_path"]
        boundary.parent.mkdir(parents=True)
        boundary.write_text(
            '{"type":"FeatureCollection","features":[{"type":"Feature","properties":{},"geometry":'
            '{"type":"Polygon","coordinates":[[[-99.2,19.3],[-99.0,19.3],[-99.0,19.5],[-99.2,19.5],[-99.2,19.3]]]}}]}',
            encoding="utf-8",
        )
        for dataset in config["datasets"].values():
            content = ("asset_id,asset_type,lon,lat\nA1,inlet,-99.1,19.4\n" if dataset["schema"] == "asset_points"
                       else "report_id,reported_at,kind,lon,lat\nE1,2023-01-01,drainage,-99.1,19.4\n")
            (root / dataset["local_path"]).write_text(content, encoding="utf-8")
    return config_root
