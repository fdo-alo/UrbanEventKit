# Configuration reference

The study area's settings belong in `config/cities/<city>/datasets.yaml`. Keep local configurations with your workspace. Copy the [template](../config/cities/_template/datasets.yaml) or use the [San Francisco example](examples/san-francisco.md). Validation loads the [canonical schemas packaged with the library](../src/urbaneventkit/schema_definitions/).

## Structure and paths

For optional monthly source-level experiments, see
[configurable source experiments](source-experiments.md). `pipeline.feature_sources`
declares independent point-event/asset sources; `feature_interactions` declares
products or ratios, and `source_ablation_strategies` selects experiment families.
These fields do not change the production forecaster or canonical target role.

| Key | Purpose |
| --- | --- |
| `city`, `display_name` | Identifier and display name |
| `default_crs` | Default reference CRS; it must match the sources |
| `analysis_crs` | Projected CRS for spatial analysis |
| `bounds` | Optional spatial filter; check its CRS before using it |
| `boundary` | Boundary source using the `boundary` schema and Polygon/MultiPolygon geometries |
| `datasets` | Adapters identified by unique keys |
| `pipeline` | Roles, profile, stages, parameters, and output paths |
| `pipeline.forecast_refresh_remote` | Whether refresh checks remote snapshots (`true`, default). `false` reuses local files and downloads only missing inputs. |
| `weather.daily_summaries` | Optional source for weather experiments |
| `status: draft`, `draft_reason` | Mark a configuration that is not operational yet |

Relative paths in a configuration under `config/` resolve against the directory containing that folder. For configuration files outside that structure, the inferred root is their containing directory. Pass the YAML path directly to the API. For city discovery, the default workspace follows `URBANEVENTKIT_PROJECT_ROOT` when set before import. You can also pass a configuration root to `list_city_configs()`.

## Dataset adapter

This example is a fragment to merge into a city YAML containing a boundary and pipeline:

```yaml
datasets:
  incidents:
    local_path: data_raw/my_city/incidents.csv
    format: csv
    schema: events
    source_city: my_city
    source_dataset: local_registry
    geometry:
      type: coordinate_columns
      longitude_column: longitude
      latitude_column: latitude
      crs: EPSG:4326
    column_map:
      record_id: event_id
      reported_date: event_date
      incident_type: event_type
    date_columns: [event_date]
    date_formats:
      event_date: '%d/%m/%Y'
    drop_missing: [event_type]
```

`column_map` maps **original name → canonical name**. `source_city` and `source_dataset` provide provenance. If a required source field has a known constant value, `constant_columns` can declare it; do not invent identifiers or dates without a source-supported rule.

| Option | Purpose |
| --- | --- |
| `source_url` | Remote snapshot; without a URL, `local_path` must exist before downloading/processing |
| `format` | Format supported by the reader, such as `csv`, `geojson`, or `gpkg` |
| `layer` | Input layer when using a GeoPackage |
| `geometry.type: existing_geometry` | Geometry already present in GeoJSON/GeoPackage |
| `geometry.type: coordinate_columns` | Build points from coordinate columns |
| `row_filters` | Filters on original names, before `column_map` |
| `drop_missing`, `drop_duplicates` | Cleanup using canonical names |
| `drop_exact_duplicates: true` | Remove completely identical rows after mapping |
| `value_map` | Normalize categories by canonical column; unlisted values are retained |
| `constant_columns` | Add constant values by column |
| `date_columns`, `date_formats` | Date columns and optional explicit formats |
| `csv_chunksize`, `read_columns` | Reduce CSV loading; include every column required by the adapter |

The `events` and `auxiliary_events` schemas describe events; `asset_points` describes point inventories; `area_covariates` describes area covariates. A dataset's presence does not mean that every workflow automatically consumes all its columns.

For `events`, required non-null fields include `event_id`, `event_date`, `event_type`, `source_city`, `source_dataset`, and Point/MultiPoint geometry. Magnitudes are optional; `event_magnitude_normalized`, if provided, must be between 0 and 1. For `asset_points`, also check `asset_id`, `asset_type`, and provenance in [its contract](../config/schemas/asset_points.yaml).

## Roles and profile

```yaml
pipeline:
  feature_profile: event_only
  dataset_roles:
    events: incidents
    assets: null
  cell_size: 500
  event_date_column: event_date
```

The core requires `events` and supports optional `assets`. With assets, use a compatible dataset and the `events_and_assets` profile. Declare auxiliary predictors for monthly experiments under `pipeline.feature_sources`.

A role can concatenate already normalized partitions:

```yaml
pipeline:
  dataset_roles:
    events:
      datasets: [incidents_2023, incidents_2024]
      operation: concat
    assets: null
```

This does not imply a spatial join or automatic deduplication across periods: review overlaps and identifier semantics.

## Enabled stages

`pipeline.enabled_workflows` is an optional list restricting stages. If explicitly declared, include the stages and dependencies you intend to use. A list for core analysis, forecasting, and validation might be:

```yaml
pipeline:
  enabled_workflows:
    - download
    - intermediate
    - grid
    - baseline
    - forecast
    - forecast_validation
    - forecast_refresh
```

The list does not create missing data or replace requirement checks. Experimental workflows `monthly`, `monthly_evaluation`, and `ablation` need their corresponding configuration and coverage. See the catalog and dependencies in [architecture](architecture.md#execution).

## Forecasts and validation

All these keys belong under `pipeline`:

| Key | Default / purpose |
| --- | --- |
| `forecast_horizon_months` | 1; positive integer horizon in months |
| `forecast_history_months` | 12; warm-up before the first training cutoff |
| `forecast_max_train_cutoffs` | 24; maximum number of mature monthly cutoffs used |
| `forecast_backtest_count` | 3; most recent eligible cutoffs for replay |
| `forecast_backtest_cutoffs` | Optional list of explicit historical cutoffs |
| `forecast_validation_run_id` | Archived version to evaluate; omission uses the published version |
| `forecast_observed_through` | Inclusive date of confirmed complete coverage; omission leaves prospective evaluation pending |
| `forecast_gpkg`, `forecast_csv`, `forecast_report` | Forecast publication paths |
| `forecast_validation_csv`, `forecast_validation_report` | Validation metrics and report paths |
| `forecast_refresh_report` | Path of the latest source check |

Set the forecast version and confirmed completeness date in YAML. Verify the completeness date with the source.

## Baseline and monthly experiments

```yaml
pipeline:
  temporal_baseline_backtest:
    cutoff_start: '2022-12-31'
    cutoff_end: auto
    cutoff_frequency: monthly
    horizons_months: [1, 3]
    primary_cutoff: latest
    primary_horizon_months: 1
```

Supported frequencies are `monthly`, `quarterly`, and `annual`. `auto` uses the latest event as the availability bound; only targets with a complete future window according to that bound are evaluated. This does not certify source completeness.

When omitted, eligible monthly parameters can be proposed from normalized coverage. They include table cutoffs and `monthly_train_end`, which also limits the end of training labels. The file `outputs/reports/<city>/monthly_parameters.json` preserves the effective proposal; inspect it before interpreting a holdout.

Configure `pipeline.feature_sources.<id>.temporal_coverage` in YAML. The monthly report records the coverage and action for each rolling event count window. See [coverage policies for rolling event counts](source-experiments.md#coverage-policies-for-rolling-event-counts).

## Outputs and precedence

Path values under `pipeline` override defaults in `ARTIFACT_DEFAULTS` in `pipeline_config.py`. For example:

```yaml
pipeline:
  forecast_gpkg: data_processed/my_city/forecast.gpkg
  forecast_csv: outputs/reports/my_city/forecast.csv
  forecast_report: outputs/reports/my_city/forecast.json
```

Use `forecast_report` for the forecast JSON path. History is saved in `forecast_history/<run_id>/` next to the configured report. Inspect effective output paths with `inspect_city_config()` or `output_paths(load_city_config(path), step)`. Manifests and preparation reports remain under `outputs/reports/<city>/`.

## Migration to UrbanEventKit

Update Python imports to `urbaneventkit` and set
`URBANEVENTKIT_PROJECT_ROOT` for default workspace discovery if needed.
Change primary dataset adapters to `schema: events`. Change
`pipeline.risk_grid_layer` to `pipeline.event_grid_layer`. The default
processed file and layer are `event_grid.gpkg` and `event_grid`.
The exported heuristic columns are `priority_score_baseline` and
`priority_level`. Update GIS styles and readers that use the old column names.
Rebuild managed workflow artifacts with the new configuration. Existing
GeoPackages and experiment outputs can be archived separately if needed.
