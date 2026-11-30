# Architecture and developer guide

UrbanRiskKit is a local Python application with a CLI and a Flask dashboard. Both use the same workflow, status, and provenance services. YAML, GeoPackages, CSVs, and JSON reports provide local storage.

## Components: C4 approach

The dashboard source editor previews and saves monthly experiment settings in the
local city YAML. `experimental/source_features.py` builds variables by cutoff and
registers their dependencies. `experimental/coverage.py` assesses declared
coverage against each rolling event window. `experimental/pipeline_runs.py`
publishes the monthly table, feature registry, and coverage report. Evaluation and
ablation read that registry to select predictors and preserve coverage masks.
[Source experiment configuration](source-experiments.md)

The diagram applies the C4 separation of people, external systems, application, and components using Mermaid `flowchart` notation. It does not depict every function or serve as a UML class diagram. Arrows represent invocation or information movement, depending on their endpoints.

<!-- diagram: architecture.mmd -->

```mermaid
flowchart TB
    User["Analyst / operator"]
    Sources["External sources: remote snapshots and local files"]
    GIS["QGIS / tabular analysis"]
    subgraph System["UrbanRiskKit - local application"]
        CLI["main.py - CLI"]
        Web["dashboard/app.py - Flask + templates + JS"]
        Editor["dashboard/sources.py - source editor and preview"]
        Monitor["dashboard/forecast.py - ForecastMonitors"]
        Jobs["dashboard/jobs.py - JobManager"]
        Worker["worker.py - subprocess per stage"]
        Config["pipeline_config.py + validation.py + schemas.py"]
        Flows["workflows.py + status.py + manifests.py"]
        Core["pipelines/core.py -> spatial_risk.py -> sf_drainage.py"]
        Prep["io.py + cleaning.py + preparation.py + geo_cleaning.py"]
        Analysis["grid.py + features.py + modeling.py"]
        Forecast["forecasting.py + forecast_validation.py"]
        Refresh["refresh.py - source checks and per-city lock"]
        Exp["experimental/ - monthly analysis and ablations"]
        Policies["experimental/coverage.py - rolling window coverage"]
        YAML[("Local city YAML and tracked schema contracts")]
        Data[("data_raw / data_intermediate / data_processed")]
        Reports[("outputs/reports + forecast_history + outputs/jobs")]
    end
    User --> CLI
    User --> Web
    YAML --> Config
    Config --> Flows
    CLI --> Flows
    CLI --> Refresh
    Web --> Flows
    Web --> Editor
    Editor --> Config
    Editor --> YAML
    Web --> Jobs
    Web --> Monitor
    Monitor --> Jobs
    Jobs --> Worker
    Worker --> Flows
    Flows --> Core
    Flows --> Forecast
    Flows --> Exp
    Flows --> Refresh
    Refresh --> Core
    Refresh --> Flows
    Core --> Prep
    Sources --> Prep
    Prep --> Data
    Data --> Analysis
    Core --> Analysis
    Forecast --> Analysis
    Exp --> Analysis
    Exp --> Policies
    Exp --> Reports
    Analysis --> Data
    Forecast --> Reports
    Flows --> Reports
    Jobs --> Reports
    Data --> Web
    Reports --> Web
    Data --> GIS
```

## Responsibilities and entry points

| Location | Responsibility |
| --- | --- |
| `main.py` | Select dashboard, status, explicit execution, experiments, or watcher |
| `dashboard/app.py`, `templates/`, `static/` | HTTP routes, city forms, mappings, jobs, and views |
| `dashboard/mapping.py` | Inspect and preview source adapters |
| `dashboard/sources.py` | Review monthly source settings, coverage policies, and experiment combinations |
| `dashboard/jobs.py` | `PipelineJob`, thread queue, subprocess supervision, and cancellation |
| `dashboard/forecast.py` | Read reports, generate offline SVG, and manage `ForecastMonitors` |
| `worker.py` | Execute a stage in a separate process and return its log |
| `workflows.py` | `WORKFLOW_STEPS` registry, dependencies, planning, and execution with manifests |
| `status.py` | Inspect files/layers and evaluate availability per workflow |
| `pipeline_config.py` | Resolve project root, dataset roles, layers, and effective paths |
| `validation.py`, `schemas.py`, `schema_definitions/` | Validate configuration and canonical contracts |
| `pipelines/core.py`, `pipelines/spatial_risk.py` | Core API; reexport the historical implementation |
| `pipelines/sf_drainage.py` | Current core implementation, reused across cities |
| `io.py`, `cleaning.py`, `preparation.py`, `geo_cleaning.py` | Acquisition, adaptation, quality, reprojection, and reporting |
| `grid.py`, `features.py`, `temporal.py`, `date_boundaries.py` | Grid, historical features, observed-date diagnostics, and temporal boundaries |
| `modeling.py` | Supervised tables, models, targets, and metrics |
| `forecasting.py`, `forecast_validation.py`, `refresh.py` | Forecasting, version evaluation, and refresh |
| `experimental/source_features.py`, `experimental/coverage.py` | Source availability, rolling count coverage policies, and feature dependencies |
| `experimental/pipeline_runs.py`, `experimental/model_experiments.py`, `experimental/ablation.py` | Monthly publication, holdout modeling, and source comparisons |
| `manifests.py`, `export.py` | Provenance, output checks, and file publication |

The reexport chain leads to `sf_drainage.py`, the shared core implementation. A clean checkout tracks `config/cities/_template/datasets.yaml` as its only city dataset YAML. The application discovers local city configurations created from the dashboard, the template, or the documented example. [San Francisco configuration](examples/san-francisco.md)

## Data flow: logical DFD

Cylinders represent stores or file groups. The experimental flow is optional. The polygonal boundary is loaded and validated to build the grid; it is not represented as an event layer in the intermediate GeoPackage. The diagram groups logical operations rather than every adapter's cleanup details.

<!-- diagram: data-flow.mmd -->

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
    Grid --> Heuristic[("risk_grid.gpkg - heuristic priority")]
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
    Saved --> Dashboard["Dashboard: forecast map and artifact status"]
    Validation --> Dashboard
    QA --> Dashboard
    MonthlyResults --> Dashboard
    MonthlyMetrics --> Dashboard
```

Sources are retained at their `local_path` locations. Preparation produces canonical layers per dataset in the intermediate GeoPackage and JSON reports, including report versions. Composed roles concatenate compatible layers after normalization. Forecasting publishes GeoPackage, CSV, and metadata, and preserves a version for later evaluation.

The monthly branch uses the same normalized layers. It filters source records by cutoff and declared availability, then checks each rolling count against reviewed coverage intervals. `warn` keeps the count, `mask` preserves missing values through interactions, and `error` stops before publishing new monthly outputs. The monthly table keeps its original values while downstream estimators impute eligible predictors using the training split. The `source_window_coverage` report in `monthly_parameters.json` lists the evidence and decision for each source, cutoff, and window.

## Execution activities

The diagram shows the common validation, planning, reuse, and execution path. In the dashboard, jobs run through `JobManager`; in the CLI, the plan is traversed directly. HTTP availability checks apply before a job is admitted; the CLI also validates through its corresponding runners, without being a literal replica of the HTTP layer.

<!-- diagram: workflow.mmd -->

```mermaid
flowchart TD
    Start(["Start: operator selects city and action"]) --> Config["Load YAML and check requirements"]
    Config --> Valid{"Configuration and mappings complete for the action?"}
    Valid -- No --> Fix["Show requirements; correct and save"]
    Fix --> Config
    Valid -- Yes --> Action{"Which action was requested?"}
    Action -- Status --> Inspect["Inspect files, layers, and manifests"]
    Inspect --> End(["End"])
    Action -- Workflow --> Plan["Plan stages and dependencies that are not ready"]
    Action -- Refresh --> Check["Lock city refresh and check sources"]
    Check --> RefreshPlan["Check download, intermediate, and forecast"]
    RefreshPlan --> Next
    Plan --> Next["Take next stage"]
    Next --> Current{"Current manifest and not forced?"}
    Current -- Yes --> Reuse["Reuse output"]
    Current -- No --> Run["Run stage and check expected outputs"]
    Run --> Success{"Completed successfully?"}
    Run -.-> Strict["Monthly strict coverage can stop publication"]
    Strict -.-> Fail
    Success -- No --> Fail["Record failure and log; correct before retrying"]
    Fail --> End
    Success -- Yes --> Save["Record provenance and artifacts"]
    Save --> More{"More stages remaining?"}
    Reuse --> More
    More -- Yes --> Next
    More -- No --> Results["Review quality, dates, and results"]
    Results --> End
```

Dependencies declared in `WORKFLOW_STEPS`:

| Stage | Direct dependency |
| --- | --- |
| `download` | None |
| `intermediate` | `download` |
| `grid`, `baseline`, `supervised`, `monthly`, `forecast`, `forecast_validation` | `intermediate` |
| `monthly_evaluation`, `ablation` | `monthly` |
| `forecast_refresh` | None declared; internally checks download, preparation, and forecasting |

`forecast_validation` reads a previously published or archived forecast even though it does not declare `forecast` as a dependency: this lets it validate a preserved prediction without replacing it. The plan includes requested stages and only dependencies that are not ready; the executor checks currency again before working. Forcing a selection does not automatically make all its ready dependencies selected stages.

## Monitor sequence

<!-- diagram: refresh-sequence.mmd -->

```mermaid
sequenceDiagram
    actor U as Operator
    participant F as Flask
    participant M as ForecastMonitors
    participant J as JobManager
    participant W as worker (subprocess)
    participant R as refresh_forecast
    participant S as Sources / files
    participant P as Workflows and manifests
    U->>F: Start automatic refresh (interval >= 30 s)
    F->>F: Check forecast_refresh availability
    F->>M: start(city, configuration, interval)
    F-->>U: Monitor state
    loop Until monitor stops or server closes
        M->>J: create_job([forecast_refresh])
        alt City busy or conflicting paths
            J-->>M: Error; monitor records the reason
        else Job admitted
            J-->>M: Queued job ID
            J->>W: Run stage using server interpreter
            W->>R: refresh_forecast(config)
            R->>R: Acquire per-city OS lock
            R->>S: run_download(overwrite=forecast_refresh_remote)
            S-->>R: Snapshots; preserve identity when identical
            R->>P: Record download if its manifest is invalid
            R->>P: run_workflow_step(intermediate)
            P->>P: Reuse or rebuild based on provenance
            R->>P: run_workflow_step(forecast)
            P->>P: Reuse or train and save version
            R->>R: Save forecast_refresh.json and release lock
            R-->>W: Result or error
            W-->>J: Log and exit code
            J->>J: Persist job state
        end
        Note over M,J: The next interval does not wait for the job to finish.
    end
    U->>F: Stop automatic refresh
    F->>M: stop(city)
    Note over U,J: A queued or active job is cancelled through Cancel job.
```

`create_app()` configures two queue workers. Each stage runs in a subprocess using the server's interpreter. `JobManager` rejects simultaneous jobs for the same city and shared outputs among active jobs in its instance; `refresh.py` adds an operating system lock for refresh cycles of the same city. The CLI watcher calls refresh directly and waits between cycles, whereas the dashboard monitor requests jobs at intervals and may find the city occupied.

Jobs are persisted in `outputs/jobs/`; after restart, previously queued or running jobs become `interrupted`. Monitors are held in memory and are not automatically reactivated on restart. Stopping the monitor does not cancel an admitted job.

## Training and forecasting timeline

<!-- diagram: forecasting-timeline.mmd -->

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

The example fixes the information cutoff at December 31, 2023. A training row with a January 31, 2023 cutoff has historical features and a February target; the last admissible row at the December cutoff has a December target. The January 2024 target belongs to the forecast and is not yet used for training. Validation dates and duration are illustrative: evaluation can occur whenever the source confirms coverage, even much later.

The mid-month case is also implemented: target dates are calculated with `temporal_target_end()` and `cutoff_end_exclusive()`. Do not replace them with calendar months when interpreting results. See [methodology](methodology.md) and [calendar boundary tests](../tests/test_calendar_boundaries.py).

## Provenance and reproducibility

Manifests live in `outputs/reports/<city>/manifests/<stage>.json`. They record options, relevant configuration, dependencies, runtime versions, and outputs. The fingerprint incorporates a hash of analytical code. Large-file identity uses path, size, and `mtime_ns`, **not a full content hash**: a change preserving those metadata may escape detection. Identical downloads preserve identity to avoid unnecessary rebuilds.

An existing file without a valid manifest may appear stale. Failed stages should not be treated as current publications. To reproduce a result, retain configuration, inputs, code version, dependency versions, manifests, and, for forecasting, the `run_id` folder; the identifier alone does not encapsulate the entire environment.

## Development and verification

Install the project in editable mode with Python >=3.11 and work from the root. Existing tests use `unittest`; pytest is not required to run them:

```powershell
python -m unittest discover -s tests -v
```

For focused changes, start with the corresponding module:

```powershell
python -m unittest discover -s tests -p test_forecasting.py -v
python -m unittest discover -s tests -p test_forecast_validation.py -v
python -m unittest discover -s tests -p test_dashboard.py -v
```

Tests use synthetic city configurations and temporary source files. They cover both feature profiles, normalization, calendar boundaries, manifests, the dashboard, mature windows, rolling count coverage, and monthly metrics. One schema test validates the YAML documented in the San Francisco example.

To add a city, follow [this guide](adding-a-city.md). To add a stage, jointly review `WORKFLOW_STEPS`, dependencies and outputs in `manifests.py`, availability and discovery in `status.py`, the runner, and tests. Keep schema definitions in `config/schemas/` synchronized with those packaged in `src/urbanriskkit/schema_definitions/` when changing a contract.
