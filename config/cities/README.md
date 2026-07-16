# City Configs

Each city should have its own config folder:

```text
config/cities/<city_slug>/datasets.yaml
```

The YAML is still the source of truth for adding a city. Helpers in
`urbanriskkit.pipeline_config` only resolve paths and validate dataset roles;
they do not generate city configs automatically.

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

