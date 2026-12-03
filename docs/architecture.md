# UrbanEventKit architecture

## Public API and orchestration

| Area | Public Python entry points |
| --- | --- |
| Workspace and contracts | `get_city_config_path`, `load_city_config`, `list_city_configs`, `load_schema`, `validate_city_config`, `validate_source_config`, `validate_dataset`, `normalize_dataset` |
| Inspection and outputs | `inspect_city_config`, `inspect_cities`, `get_pipeline_path`, `output_paths`, `manifest_valid`, `selected_forecast_path`, `validate_managed_paths` |
| Workflows | `workflow_catalog`, `resolve_workflow_steps`, `plan_workflow`, `run_workflow_step`, `run_core_pipeline`, `WORKFLOW_PRESETS` |
| Experiments | `source_specs`, `feature_catalog`, `ablation_sets`, `STRATEGIES`, `MONTHLY_KEYS` |
| Forecast refresh | `refresh_forecast`, `watch_forecast` |

Import these functions from `urbaneventkit.api`. The module also exposes
`resolve_local_path`, `positive_integer`, and `atomic_json` for consumers that
prepare workspace files. The [user guide](user-guide.md) shows typical calls.

## Components

The distribution packages the Python library and canonical YAML contracts. A caller supplies its study area configuration and inputs in a separate workspace.

```mermaid
flowchart TB
    Caller["Python scripts and notebooks"] --> API["urbaneventkit.api"]
    API --> Config["pipeline_config, schemas, validation"]
    Yaml[("Study area YAML and packaged YAML schemas")] --> Config
    API --> Workflow["workflows: catalog, planning, execution"]
    Workflow --> Status["status and manifests: readiness, reuse, provenance"]
    Config --> Status
    Workflow --> Core["pipelines.core and spatial_events: event_workflow"]
    Workflow --> Forecast["forecasting and forecast_validation"]
    Workflow --> Experiment["experimental: monthly tables, evaluation, ablation"]
    API --> Refresh["refresh: source polling and per-area lock"]
    Workflow --> Refresh
    Refresh --> Workflow
    Refresh --> Core
    Config --> Core
    Inputs[("Local and remote data sources")] --> Prep["io, cleaning, geo_cleaning, preparation"]
    Core --> Prep
    Prep --> Layers[("Normalized GeoPackage layers")]
    Prep --> QA["Schema, geometry, duplicate and coverage diagnostics"]
    Layers --> Grid["grid and features: cells, density, recency, priority"]
    Core --> Grid
    Grid --> Model["modeling: labeled tables, benchmarks, estimators"]
    Forecast --> Model
    Experiment --> Model
    Layers --> Experiment
    Experiment --> Coverage["temporal and experimental.coverage: mature labels and source policies"]
    Coverage --> Experiment
    Grid --> Export["export and manifests: GeoPackage, CSV, JSON"]
    Model --> Export
    Forecast --> Export
    Experiment --> Export
    QA --> Export
    Export --> Artifacts[("Processed data, reports and versioned forecasts")]
    Artifacts --> Status
```

## Data flow

Source adapters filter and map original fields, normalize dates and geometries, and validate canonical contracts. The grid and modeling stages use normalized layers and the configured boundary. The monthly branch adds optional sources, weather, interaction features, and holdout evaluation.

```mermaid
flowchart LR
    Remote["Remote snapshots - source_url"] --> Acquire["1. Download / preserve identity when unchanged"]
    Local["User-provided files"] --> Raw[("data_raw - local_path")]
    Acquire --> Raw
    Rules[("City YAML + schemas")] -.-> Normalize
    Raw --> Normalize["2. Filter source, map fields, normalize dates and geometry"]
    Normalize --> Prepare["3. Clean, reproject, and validate contracts"]
    Prepare --> QA[("preparation - exclusions, duplicates, and coverage")]
    Prepare --> Intermediate[("intermediate.gpkg - canonical layers")]
    Boundary["Validated polygonal boundary"] --> Grid["4. Clipped grid + counts + historical features"]
    Intermediate --> Grid
    Grid --> Heuristic[("event_grid.gpkg - heuristic priority")]
    Intermediate --> Training["5. Cell-cutoff tables with mature future labels"]
    Boundary --> Training
    Training --> Fit["6. Train count model"]
    Grid --> Infer["7. Infer at observed cutoff without future labels"]
    Fit --> Infer
    Infer --> Saved[("forecast.gpkg + CSV + JSON + history")]
    Intermediate --> Replay["8. Replay training at historical cutoffs"]
    Replay --> Metrics["9. Evaluate counts and rankings"]
    Saved --> Metrics
    Coverage["Subsequent observations + coverage confirmation"] --> Metrics
    Metrics --> Validation[("forecast_validation.json / CSV")]
    Intermediate --> Monthly["Monthly features from normalized event and asset layers"]
    Weather["Optional daily weather summaries"] --> Monthly
    Rules -.-> Policy{"Rolling event window meets declared coverage?"}
    Monthly --> Policy
    Policy -- "Yes or warn" --> Counts["Keep observed count"]
    Policy -- "Mask" --> Missing["Keep missing count through interactions"]
    Policy -- "Error" --> Failure["Log failure before publishing"]
    Counts --> MonthlyResults[("Monthly table, feature registry, coverage report")]
    Missing --> MonthlyResults
    MonthlyResults --> Experiments["Evaluate and ablate on the temporal holdout"]
    Experiments --> MonthlyMetrics[("Monthly summary and per-cutoff metrics")]
```

## Execution

The standard workflow keys are `download`, `intermediate`, `grid`, `baseline`, `supervised`, `monthly`, `monthly_evaluation`, `ablation`, `forecast`, `forecast_validation`, and `forecast_refresh`. Dependencies, requirements, and experimental flags are defined by the workflow registry and status checks.

```mermaid
flowchart TD
    Start["Caller passes a study area YAML"] --> Inspect["Inspect configured sources, artifacts and workflow availability"]
    Inspect --> Requested{"Run selected stages?"}
    Requested -- No --> Result["Return status"]
    Requested -- Yes --> Plan["plan_workflow orders dependencies and omits ready dependencies"]
    Plan --> Next["Call run_workflow_step for the next stage"]
    Next --> Current{"Manifest current and no overwrite?"}
    Current -- Yes --> Reuse["Reuse published output"]
    Current -- No --> Run["Record running state and execute the workflow"]
    Run --> Success{"Stage completes and required outputs exist?"}
    Success -- No --> Fail["Record failure and propagate exception"]
    Success -- Yes --> Save["Record completed manifest and artifact identities"]
    Save --> More{"Another planned stage?"}
    Reuse --> More
    More -- Yes --> Next
    More -- No --> Final["Review reports and artifacts"]
```

## Forecast refresh

The refresh API holds an operating system lock for the study area. It checks remote sources or reuses local files according to configuration, then runs preparation and forecasting through managed stages. The polling loop runs in the caller's process.

```mermaid
sequenceDiagram
    actor Caller as Python caller
    participant Refresh as refresh_forecast
    participant IO as Source acquisition
    participant Workflow as run_workflow_step
    participant Artifacts as Workspace and manifests
    Caller->>Refresh: refresh_forecast(config_path)
    Refresh->>Artifacts: Acquire per-area refresh lock
    Refresh->>IO: Check configured snapshots under the refresh policy
    IO-->>Refresh: Preserve local identity when bytes match
    opt Download manifest is invalid
        Refresh->>Workflow: Run download
    end
    Refresh->>Workflow: Run intermediate and forecast in order
    Workflow->>Artifacts: Reuse valid outputs or rebuild stale stages
    alt Refresh succeeds
        Refresh->>Artifacts: Record completed cycle and release lock
        Refresh-->>Caller: Return report
    else Refresh fails after lock acquisition
        Refresh->>Artifacts: Record failure and release lock
        Refresh-->>Caller: Propagate exception
    end
    Note over Caller,Refresh: watch_forecast repeats cycles and retries failed refreshes
```

## Forecast timing

The dates illustrate a mature training label and subsequent forecast validation. Day-level cutoffs include the entire cutoff day, and target windows use an exclusive upper bound.

```mermaid
gantt
    title Illustrative example - one-month horizon and December 31, 2023 cutoff
    dateFormat YYYY-MM-DD
    axisFormat %Y-%m
    section History known at cutoff C
    12-month warm-up from first event :warm, 2022-01-01, 2023-01-01
    Features for a row with cutoff T = January 31 :feat, 2022-01-01, 2023-02-01
    Label for that row [February 1, March 1) :label, 2023-02-01, 2023-03-01
    Last mature monthly label [December 1, January 1) :last, 2023-12-01, 2024-01-01
    section Generation
    C = December 31, full day included :milestone, cut, 2023-12-31, 0d
    Inference after cutoff without future labels :milestone, inf, 2024-01-01, 0d
    Target [January 1, February 1) :future, 2024-01-01, 2024-02-01
    section Subsequent validation
    Confirm source complete through January 31 inclusive :milestone, cover, 2024-02-01, 0d
    Evaluate saved version on its unchanged grid :eval, 2024-02-01, 2024-02-08
```

## Validation, export, and reproducibility

- Preparation records exclusions, invalid dates and geometries, duplicate
  reports, and temporal diagnostics. The normalized layers are exported to an
  intermediate GeoPackage.
- Grid construction clips a regular grid to the boundary. Counts, densities,
  recency, and optional point-asset features feed heuristic rankings and
  temporal modeling. QA reports describe cell and feature distributions.
- Modeling builds labeled cell-cutoff tables and rolling temporal benchmarks.
  The production forecaster fits a count model on mature labels. Historical
  replay retrains on data available at each cutoff, and prospective validation
  scores a saved forecast against later confirmed observations.
- Monthly experiments track feature provenance and apply rolling coverage
  policies before holdout evaluation and ablation. The main reports and
  per-cutoff tables retain distinct metric aggregation scopes.
- Exports write GeoPackage, CSV, or JSON artifacts. Manifests record stage
  status, code and configuration provenance, input and output identities, and
  runtime versions. Forecast reports preserve versioned files in history.

See [methodology](methodology.md) for interpretation and
[source experiments](source-experiments.md) for source coverage and ablation.

## Development

Install the core package with `python -m pip install -e .`. For the complete
repository test suite, the existing optional runner tests also require
`python -m pip install -e ./runner`. Run `python -m unittest discover -s tests -v`
from the source directory. The suite uses temporary workspace fixtures.

When contributing a change, preserve the declared stage dependencies,
configuration precedence, and report semantics. Update both the packaged
schemas under `src/urbaneventkit/schema_definitions/` and the reference copies
under `config/schemas/` if a contract changes. Keep the [editable diagrams](diagrams/README.md)
synchronized with the Mermaid blocks above.
