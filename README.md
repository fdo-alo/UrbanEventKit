# UrbanEventKit

UrbanEventKit is a Python library for analyzing and forecasting geospatial events
from timestamped point records. Use it to normalize sources, aggregate events
into a common grid, compare prioritization methods, and estimate future
recorded event counts by cell. A study area can represent a city or any region
with a suitable polygon boundary, projected CRS, and event history.

## Install

UrbanEventKit requires Python 3.11 or newer.

### Python library

Install directly from GitHub with Git available.

```console
python -m pip install "git+https://github.com/fdo-alo/UrbanEventKit.git"
```

To install from a local source checkout, run this command in the directory
containing [pyproject.toml](pyproject.toml).

```console
python -m pip install .
```

For development, use `python -m pip install -e .`. You can keep your study area
configurations and data in a separate workspace.

### Optional runner for the CLI and web dashboard

The optional runner provides a command-line interface and an interactive local
web dashboard. Use the dashboard to check study area inputs, run workflows, and
view forecasts. Install the runner in the same Python environment as the library.

```console
python -m pip install "git+https://github.com/fdo-alo/UrbanEventKit.git#subdirectory=runner"
```

Start the dashboard from your workspace.

```console
urbaneventkit --web
```

To point the dashboard at a different workspace and set the host and port
explicitly, use this command.

```console
urbaneventkit --web --project-root ./workspace --host 127.0.0.1 --port 5000
```

Open [http://127.0.0.1:5000](http://127.0.0.1:5000) in your browser. For help
setting up your data, see [Adding a study area](docs/adding-a-city.md).

Show the available CLI options with this command.

```console
urbaneventkit --help
```

You can run all core analytical workflows through the Python API with only the
library installed.

## First analysis

Save the following as a Python script and run it in a writable directory. It
creates a synthetic study area with one event, then builds the event grid through
the same workflow API used for real data.

```python
import json
from pathlib import Path

import yaml

from urbaneventkit.api import inspect_city_config, plan_workflow, run_workflow_step

workspace = Path("example-workspace")
workspace.mkdir(exist_ok=True)
boundary = {
    "type": "Polygon",
    "coordinates": [[[-99.12, 19.38], [-99.08, 19.38], [-99.08, 19.42],
                     [-99.12, 19.42], [-99.12, 19.38]]],
}
(workspace / "boundary.geojson").write_text(json.dumps(boundary), encoding="utf-8")
(workspace / "reports.csv").write_text(
    "event_id,event_date,event_type,lon,lat\nE1,2024-01-15,service_request,-99.1,19.4\n",
    encoding="utf-8",
)
config = {
    "city": "example",
    "display_name": "Example study area",
    "default_crs": "EPSG:4326",
    "analysis_crs": "EPSG:32614",
    "boundary": {
        "schema": "boundary", "format": "geojson", "local_path": "boundary.geojson",
        "geometry": {"type": "existing_geometry", "crs": "EPSG:4326"},
    },
    "datasets": {
        "reports": {
            "schema": "events", "format": "csv", "local_path": "reports.csv",
            "source_city": "example", "source_dataset": "reports",
            "date_columns": ["event_date"],
            "geometry": {
                "type": "coordinate_columns", "crs": "EPSG:4326",
                "longitude_column": "lon", "latitude_column": "lat",
            },
        },
    },
    "pipeline": {
        "feature_profile": "event_only",
        "dataset_roles": {"events": "reports"},
        "cell_size": 1000,
    },
}
config_path = workspace / "datasets.yaml"
config_path.write_text(yaml.safe_dump(config), encoding="utf-8")
for step in plan_workflow(config_path, ["grid"]):
    run_workflow_step(step, config_path)

print(workspace / "data_processed" / "example" / "event_grid.gpkg")
print([(stage["key"], stage["state"]) for stage in inspect_city_config(config_path)["stages"]])
```

For real data, start with the [YAML template](config/cities/_template/datasets.yaml)
or the [San Francisco example](docs/examples/san-francisco.md). Configure a boundary
and a projected CRS suitable for the region. Map point coordinates, event IDs,
dates, event types, and provenance to the [canonical schema](config/schemas/events.yaml).
The target role accepts one or several compatible sources. For a core asset
inventory, use `events_and_assets`. For experiments, declare auxiliary point
events or asset inventories with `pipeline.feature_sources` and optionally supply
daily weather summaries.

## Workflows and outputs

Use `workflow_catalog()` to discover stages and `inspect_city_config()` to check
source and artifact availability. Pass selected keys to `plan_workflow()` and
execute the returned steps in order with `run_workflow_step()`. Use
`WORKFLOW_PRESETS["core"]` for the standard download, preparation, grid, and
baseline stages.

| Select | Results |
| --- | --- |
| `grid` | GeoPackage cells, historical event features, and a heuristic priority score |
| `baseline`, `supervised` | Rolling-cutoff benchmarks and labeled cell-cutoff data |
| `forecast`, `forecast_validation` | Estimated recorded-event counts, versioned forecasts, historical replay, and prospective validation when a saved forecast has mature observations |
| `monthly_evaluation`, `ablation` | Monthly feature and holdout results, source comparisons, and per-cutoff metrics |

By default, the workspace contains `data_intermediate/<city>/` for normalized
layers, `data_processed/<city>/` for GeoPackages, and `outputs/reports/<city>/`
for manifests, diagnostics, JSON reports, and CSV tables. Open GeoPackages in a
GIS or read them with GeoPandas. Check dates, sample counts, exclusions, and the
forecast version in the reports before comparing results.

Priority scores are heuristic rankings. Count estimates depend on recorded
observations, local coverage, forecast horizon, and the training period. They
cannot establish physical hazard, causal effects, or calibrated incident
probabilities. The one-event example is for checking the grid workflow. Forecasts
and temporal holdouts require sufficient dated history and complete target windows.

See the [documentation index](docs/README.md) for [configuration](docs/configuration.md),
[forecast methodology](docs/methodology.md), [coverage and experiments](docs/source-experiments.md),
[architecture](docs/architecture.md), and [troubleshooting](docs/troubleshooting.md).

## License

UrbanEventKit is licensed under the Apache License, Version 2.0.
See the [license text](LICENSE) for details.

## Citation

If you use UrbanEventKit in research, please cite the version you used.
See [CITATION.cff](CITATION.cff) for the software citation metadata.

## Data Availability

External datasets are not distributed with this repository. Obtain them from
their respective providers and follow the providers' terms of use. The
[synthetic example](#first-analysis) generates its own boundary and event data
at runtime and requires no external datasets.
