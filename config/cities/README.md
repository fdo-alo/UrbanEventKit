# City Configs

Each city should have its own config folder:

```text
config/cities/<city_slug>/datasets.yaml
```

The YAML is still the source of truth for adding a city. Helpers in
`urbanriskkit.pipeline_config` only resolve paths and validate dataset roles;
they do not generate city configs automatically.

Start from `config/cities/_template/datasets.yaml`. A city may use different
source column names and file formats, but every dataset must normalize to one
of the contracts in `config/schemas`.

Required pipeline roles:

```yaml
pipeline:
  dataset_roles:
    events: <risk_events_dataset_key>
    assets: <asset_points_dataset_key>
```

Optional role:

```yaml
pipeline:
  dataset_roles:
    auxiliary_events: <auxiliary_events_dataset_key>
```

`boundary` remains a required top-level dataset and must use the `boundary`
schema. Weather is optional and only used by experimental pipelines.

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
