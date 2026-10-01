# City Configs

Each city should have its own config folder:

```text
config/cities/<city_slug>/datasets.yaml
```

The YAML is still the source of truth for adding a city. It can be edited
directly, or generated dataset by dataset from the dashboard's **Add dataset**
and **Map columns** flow. The UI always shows the proposed canonical mapping
and a normalized preview before it saves the adapter.

Start from `config/cities/_template/datasets.yaml`. A city may use different
source column names and file formats, but every dataset must normalize to one
of the contracts in `config/schemas`.

Required pipeline role:

```yaml
pipeline:
  dataset_roles:
    events: <risk_events_dataset_key>
```

A role can combine multiple source partitions after each one normalizes to the
same schema:

```yaml
pipeline:
  dataset_roles:
    events:
      datasets: [risk_events_2023, risk_events_2024]
      operation: concat
```

The point asset role is optional. When it is configured, supervised workflows
add asset counts, densities, and event-per-asset features:

```yaml
pipeline:
  dataset_roles:
    assets: <asset_points_dataset_key>
```

Cities without a verified point asset inventory may use an event-only profile:

```yaml
pipeline:
  feature_profile: event_only
  dataset_roles:
    events: <risk_events_dataset_key>
    assets: null
  enabled_workflows: [download, intermediate, grid, baseline, supervised]
```

Event-only grids omit asset counts, densities, and event-per-asset features.
The supervised workflow remains available and records `feature_profile` as
`event_only`. Monthly modeling can also run without assets when its weather and
output settings are configured. `enabled_workflows` keeps genuinely unsupported
stages disabled in the dashboard.

Temporal backtests are source-independent after the events dataset normalizes
to `event_date` and point geometry. Configure their generated cutoffs and
horizons under `pipeline.temporal_baseline_backtest`; scenarios without a
complete observed future window are skipped automatically. See the city
template for the available fields.

Optional role:

```yaml
pipeline:
  dataset_roles:
    auxiliary_events: <auxiliary_events_dataset_key>
```

`boundary` remains a required top-level dataset and must use the `boundary`
schema. Weather is optional and only used by experimental pipelines.

Relative input and output paths are resolved against the project containing
the `config` directory, so CLI and Python calls do not depend on the current
working directory.

## Geometry strategies

Use an existing geometry from GeoJSON or GeoPackage:

```yaml
geometry:
  type: existing_geometry
  crs: EPSG:4326
```

Or build point geometry from CSV columns:

```yaml
geometry:
  type: coordinate_columns
  longitude_column: longitud
  latitude_column: latitud
  crs: EPSG:4326
```

## Category normalization

`column_map` renames source columns to canonical names. `value_map` optionally
normalizes city-specific category values while preserving values that are not
listed:

```yaml
column_map:
  tipo_infraestructura: asset_type
value_map:
  asset_type:
    coladera_pluvial: storm_drain
    pozo_de_visita: manhole
```

A dataset without `source_url` is treated as a local input and must already
exist at `local_path`.

## Draft configs

Use `status: draft` plus a concise `draft_reason` when sources are documented
but the city cannot run safely yet. The dashboard will list the city as an
incomplete configuration and will block workflow execution until the draft
marker is removed.
