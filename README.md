# UrbanRiskKit

UrbanRiskKit is a configurable geospatial pipeline for city risk modeling. The
current example is San Francisco drainage/sewer 311 risk, but the code is
structured so another city can be added by changing dataset paths, column maps,
CRS settings, and pipeline roles in YAML.

## Current Structure

- `urbanriskkit.pipelines.core` contains the core pipeline:
  download, normalize, build the risk grid, and run baseline temporal
  evaluation.
- `urbanriskkit.experimental` contains optional research layers:
  weather features, auxiliary event features such as trash 311, monthly
  temporal holdouts, and ablation experiments.
- `urbanriskkit.pipeline_config` resolves city config, output paths, layers,
  and canonical dataset roles.
- `config/schemas` defines normalized columns, types, nullability, and allowed
  geometry types independently from any city's source fields.

## Core Pipeline

From the command line:

```bash
python main.py --city san_francisco
```

## Local Dashboard

Start the local pipeline dashboard:

```bash
python main.py
```

`--web` is also available when an explicit dashboard flag is preferred. The
core pipeline no longer runs implicitly when `main.py` starts. To run it from
the terminal instead of the dashboard, use:

```bash
python main.py --city san_francisco --run-core
```

Open `http://127.0.0.1:5000` to inspect configured cities, validate and upload
city YAML files, review generated artifacts, and run one or more workflow
stages. The dashboard reports filesystem and GeoPackage-layer status without
loading datasets into a map.

The same status and workflow services are available from the CLI:

```bash
python main.py --city san_francisco --status
python main.py --city san_francisco --steps grid baseline
```

Missing dependencies are added only when their outputs are not ready.

Or directly from Python:

```python
from urbanriskkit.pipelines.core import run_core_pipeline

run_core_pipeline("config/cities/san_francisco/datasets.yaml")
```

The core expects these canonical dataset roles:

```yaml
pipeline:
  dataset_roles:
    events: sewer_311_events
    assets: stormwater_assets
    auxiliary_events: trash_311_events
```

For a different city, keep the role names and point them to that city's dataset
keys. The actual columns are normalized through each dataset's `column_map`.

## Optional Experiments

Weather/trash/monthly ML are not required for the core product flow. They live
in `urbanriskkit.experimental.pipeline_runs` and can be run after the
intermediate datasets exist.

From the command line:

```bash
python main.py --city san_francisco --experiments
```

```python
from urbanriskkit.experimental.pipeline_runs import (
    run_build_monthly_weather_supervised_table,
)
from urbanriskkit.experimental.ablation import run_monthly_ablation_evaluation

config_path = "config/cities/san_francisco/datasets.yaml"

run_build_monthly_weather_supervised_table(config_path)
run_monthly_ablation_evaluation(config_path)
```

## Adding Another City

Create a new file such as:

```text
config/cities/<city_slug>/datasets.yaml
```

Then configure:

- `default_crs`, `analysis_crs`, `bounds`, and `boundary`.
- `datasets` with `local_path`, `source_url`, `schema`, geometry settings, and
  `column_map`.
- `pipeline.dataset_roles.events` for the main incident/risk event dataset.
- `pipeline.dataset_roles.assets` for infrastructure assets.
- Optional `pipeline.dataset_roles.auxiliary_events` for predictors such as
  trash, calls, complaints, or maintenance events.
- Optional `weather.daily_summaries` if the experimental weather pipeline is
  needed.

The goal is that new cities require YAML changes first, not new pipeline code.
Use `config/cities/_template/datasets.yaml` as a starting point. CSV point
datasets can declare `geometry.type: coordinate_columns`, and source category
values can be normalized with `value_map`.

You can run a city by slug:

```bash
python main.py --city <city_slug>
```

or by passing a config path directly:

```bash
python main.py --config config/cities/<city_slug>/datasets.yaml
```
