# San Francisco drainage example

This case study uses sewer issues from San Francisco 311 as target events,
stormwater assets as the core point inventory, and trash-related 311 reports
and daily station weather in optional monthly experiments.

Save the configuration below in `config/cities/san_francisco/datasets.yaml`
in your workspace. For monthly experiments, provide the weather CSV at
`weather.daily_summaries.local_path` with the configured fields and units.
The download stage can fetch the configured DataSF snapshots. Check provider
terms, snapshot coverage, and row limits before running an analysis.

```python
from pathlib import Path

from urbaneventkit.api import WORKFLOW_PRESETS, plan_workflow, run_workflow_step

config = Path("config/cities/san_francisco/datasets.yaml")
for step in plan_workflow(config, (*WORKFLOW_PRESETS["core"], "forecast")):
    run_workflow_step(step, config)
```

To run the optional experiments, plan `WORKFLOW_PRESETS["experiments"]` with
the same configuration after checking the weather input and historical split.

The dates below reproduce a historical setup. Review snapshot dates, URL row
limits, and training and evaluation dates for the data you use. The `warn`
policy keeps observed counts when coverage is unknown. Declare reviewed
intervals before using a stricter policy.
[Coverage policy reference](../source-experiments.md#coverage-policies-for-rolling-event-counts) · [Configuration reference](../configuration.md)

```yaml
city: san_francisco
display_name: San Francisco
default_crs: EPSG:4326
analysis_crs: EPSG:7131

bounds:
  minx: -122.55
  miny: 37.68
  maxx: -122.25
  maxy: 37.84

boundary:
  schema: boundary
  source: datasf
  dataset_id: wamw-vt4s
  source_url: "https://data.sfgov.org/resource/wamw-vt4s.geojson?$limit=500000"
  local_path: data_raw/san_francisco/bay_area_county_polygons.geojson
  format: geojson
  geometry:
    type: existing_geometry
    crs: EPSG:4326
  filter:
    column: county
    value: San Francisco

datasets:
  stormwater_assets:
    source: datasf
    dataset_id: jtgq-b7c5
    source_url: "https://data.sfgov.org/resource/jtgq-b7c5.geojson?$limit=500000"
    local_path: data_raw/san_francisco/stormwater_assets.geojson
    format: geojson
    schema: asset_points
    geometry:
      type: existing_geometry
      crs: EPSG:4326
    source_city: san_francisco
    source_dataset: stormwater_inlets_drains_catch_basins
    column_map:
      puc_maximo_asset_id: asset_id
      drain_type: asset_type
      system_use: system_use
      system_use_code: system_use_code
      dpw_node_id: dpw_node_id
      analysis_neighborhood: neighborhood
      supervisor_district: supervisor_district
      data_as_of: data_as_of
      data_loaded_at: data_loaded_at
    date_columns:
      - data_as_of
      - data_loaded_at

  sewer_311_events:
    source: datasf
    dataset_id: vw6y-z8j6
    source_url: "https://data.sfgov.org/resource/vw6y-z8j6.geojson?$limit=500000&$where=service_name='Sewer Issues'"
    local_path: data_raw/san_francisco/sewer_311_events.geojson
    format: geojson
    schema: events
    geometry:
      type: existing_geometry
      crs: EPSG:4326
    source_city: san_francisco
    source_dataset: sf_311_cases
    column_map:
      service_request_id: event_id
      requested_datetime: event_date
      service_name: event_type
      service_subtype: event_subtype
      status_description: status
      address: address
      agency_responsible: responsible_agency
    date_columns:
      - event_date
      - closed_date

  trash_311_events:
    source: datasf
    dataset_id: vw6y-z8j6
    source_url: "https://data.sfgov.org/resource/vw6y-z8j6.geojson?$limit=2000000&$where=service_name%20in(%27Street%20and%20Sidewalk%20Cleaning%27,%27Litter%20Receptacles%27)"
    local_path: data_raw/san_francisco/trash_311_events.geojson
    format: geojson
    schema: auxiliary_events

    geometry:
      type: existing_geometry
      crs: EPSG:4326

    source_city: san_francisco
    source_dataset: sf_311_cases

    column_map:
      service_request_id: event_id
      requested_datetime: event_date
      service_name: event_type
      service_subtype: event_subtype
      status_description: status
      address: address
      agency_responsible: responsible_agency

    date_columns:
      - event_date
      - closed_date

pipeline:
  display_name: Drainage events
  feature_profile: events_and_assets
  dataset_roles:
    events: sewer_311_events
    assets: stormwater_assets

  cell_size: 500
  event_date_column: event_date
  forecast_horizon_months: 1
  forecast_history_months: 12
  forecast_max_train_cutoffs: 24
  intermediate_gpkg: data_intermediate/san_francisco/sf_drainage_intermediate.gpkg
  processed_gpkg: data_processed/san_francisco/sf_drainage_event_grid.gpkg
  event_grid_layer: event_grid
  temporal_baseline_gpkg: data_processed/san_francisco/sf_temporal_baseline_evaluation.gpkg
  temporal_baseline_layer: temporal_baseline_grid
  temporal_baseline_csv: outputs/reports/temporal_baseline_evaluation.csv
  temporal_baseline_main_cutoff: "2022-12-31"
  temporal_baseline_cutoffs:
    - "2018-12-31"
    - "2019-12-31"
    - "2020-12-31"
    - "2021-12-31"
    - "2022-12-31"
  supervised_gpkg: data_processed/san_francisco/sf_supervised_grid_table.gpkg
  supervised_layer: supervised_grid_table
  supervised_csv: outputs/reports/sf_supervised_grid_table.csv
  supervised_cutoffs:
    - "2018-12-31"
    - "2019-12-31"
    - "2020-12-31"
    - "2021-12-31"
    - "2022-12-31"
  future_window_months: 12
  weather_supervised_gpkg: data_processed/san_francisco/sf_supervised_grid_table_weather.gpkg
  weather_supervised_layer: supervised_grid_table_weather
  weather_supervised_csv: outputs/reports/sf_supervised_grid_table_weather.csv

  monthly_supervised_gpkg: data_processed/san_francisco/sf_monthly_supervised_grid_table_weather.gpkg
  monthly_supervised_layer: monthly_supervised_grid_table_weather
  monthly_supervised_csv: outputs/reports/sf_monthly_supervised_grid_table_weather.csv
  feature_sources:
    trash:
      type: point_events
      dataset: trash_311_events
      windows_days: [90, 365, 1095]
      temporal_coverage:
        action: warn
        min_coverage: 1.0
        # Declare reviewed intervals here when available.
    infrastructure:
      type: point_assets
      dataset: stormwater_assets
  feature_interactions:
    - name: trash_rain_30d_product
      inputs: [source_trash_count_90d, precip_mm_30d]
      operation: product
    - name: trash_per_infrastructure
      inputs: [source_trash_count, source_infrastructure_count]
      operation: ratio
  wet_season_months: [11, 12, 1, 2, 3, 4]

  monthly_supervised_start: "2018-01-31"
  monthly_supervised_end: "2022-12-31"
  monthly_future_window_months: 3

  monthly_train_end: "2021-12-31"
  monthly_test_year: 2022
  ablation_output_dir: outputs/reports/san_francisco
  ablation_gpkg_dir: data_processed/san_francisco

weather:
  daily_summaries:
    source: ncei_daily_summaries
    station_id: USW00023272
    station_name: SAN FRANCISCO DOWNTOWN, CA US
    local_path: data_raw/san_francisco/weather/USW00023272_daily_summaries.csv

    date_column: DATE
    precipitation_column: PRCP
    maximum_temperature_column: TMAX
    minimum_temperature_column: TMIN

    weather_type_columns:
      fog: WT01
      thunder: WT03
      rain: WT16
      snow: WT18

    units:
      precipitation: tenths_mm
      temperature: tenths_celsius
```
