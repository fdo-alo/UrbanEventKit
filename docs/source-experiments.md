# Configurable source experiments

The monthly experiment pipeline uses one feature registry for target-history,
calendar, independently configured point-event and point-asset sources, weather
summaries, and explicit interactions. Every monthly table publishes this registry;
all-source evaluation and source-level ablation require it. Source features are
current experiment metadata, not a reader or adapter for previous results.
Core event normalization, grid generation and production forecasting remain
separate workflows.

## Configuration

Declare every input under the existing top-level `datasets` mapping. Event
sources use `auxiliary_events` or `risk_events`; asset sources use `asset_points`.
The normal data adapters, column mappings and geometry settings still apply.
Additional timestamps must survive normalization: include them in the dataset's
`date_columns` and configure `date_formats` when necessary. Names in the example
refer to normalized columns and existing dataset keys, not file paths.
[Complete San Francisco configuration](examples/san-francisco.md)

```yaml
pipeline:
  feature_sources:
    observations_a:
      type: point_events
      dataset: auxiliary_a
      windows_days: [30, 90, 365]
      date_column: event_date
      available_at_column: published_at
      temporal_coverage:
        action: mask
        min_coverage: 0.90
        intervals:
          - {start: '2022-01-01', end: '2023-08-31'}
          - {start: '2023-10-01', end: '2024-12-31'}
    observations_b:
      type: point_events
      datasets: [auxiliary_b_2023, auxiliary_b_2024]
      windows_days: [30, 90]
    inventory_a:
      type: point_assets
      dataset: asset_inventory_a
      available_at_column: known_at
    inventory_b:
      type: point_assets
      dataset: asset_inventory_b
  feature_interactions:
    - name: observations_a_b_product
      operation: product
      inputs:
        - source_observations_a_count_30d
        - source_observations_b_count_90d
    - name: observations_per_inventory
      operation: ratio
      inputs: [source_observations_a_count, source_inventory_a_count]
  source_ablation_strategies:
    - target_only
    - add_one_source
    - leave_one_source_out
    - all_sources
```

The top-level datasets are normalized once and may be used by different workflows.
Core `dataset_roles.events` defines the target. The core `assets` role controls
core grids and production forecasts; monthly experiments include an asset source
only when it is explicitly declared under `feature_sources`. There is no implicit
monthly import of auxiliary roles or source-specific column groups. Each source's
`datasets` list combines partitions of that source; separate source IDs remain
independently identifiable. The IDs `target` and `weather` are reserved.

Run the normal workflows:

```bash
python main.py --city <city_slug> --steps monthly monthly_evaluation ablation
```

## Variables and provenance

Each source creates `source_<id>_count` and `source_<id>_density` (count per
effective square kilometer). Event sources additionally create
`source_<id>_count_<days>d` and `source_<id>_days_since_last`. Windows are day
durations, not calendar months. With `warn`, empty sources produce zero counts
and missing recency. Geometry assignment retains the existing `within` predicate and CRS
reprojection; boundary points may remain unassigned.

A `.features.json` sidecar beside the monthly CSV records each variable's source
dependencies and operation, configured windows, source datasets, interactions,
and the saved GeoPackage's filesystem identity. Evaluation requires this
metadata to match the table and source configuration. The workflow manifest
also tracks configuration, code and input changes. Existing test outputs without
a matching registry must be rebuilt; no metadata is inferred or migrated. Unregistered table columns,
including future labels, cannot be interaction inputs or automatic predictors.

Interactions support multiplication and ratios of two already registered
variables, including earlier interactions. Their dependencies are the union of
their inputs' dependencies. Ratios with zero denominators produce missing
values. The monthly evaluators preserve missing values for coverage-masked
features and their dependent interactions. Other predictors retain the existing
zero-fill behavior.

## Coverage policies for rolling event counts

In YAML, set `pipeline.feature_sources.<id>.temporal_coverage` for a point-event
source. The same settings are available under **Sources and ablation** in the
dashboard. Each interval declares inclusive dates for which the source's
records are considered complete as of the analysis cutoff. Use reviewed source
information and split intervals around known gaps. Overlaps count once. Omit
`intervals` (leave the dashboard field blank) for unknown coverage. Use
`intervals: []` (enter `none` in the dashboard) to declare zero covered days.
The first or last event, the number of days with events, and seasonal warnings
are insufficient evidence of complete observation.

The policy checks each rolling count window at each monthly cutoff. It divides
the duration covered by the declared intervals by the window duration, using the
same time boundaries as the count. The default `min_coverage` is `1.0` and valid
thresholds are greater than zero and at most one. The chosen action applies when
the fraction is below that threshold or when coverage is unknown.

| Action | Behavior |
| --- | --- |
| `warn` (default) | Keep the count of recorded, visible events and log a summary. |
| `mask` | Set the window count to missing across the grid, including cells that would otherwise have a zero. Dependent interactions propagate the missing values. |
| `error` | Stop the monthly build before publishing new results. The error identifies the source, cutoff and window. |

A window that meets the threshold keeps the observed count. With 10 confirmed
days out of 90 and 30 recorded events, the report shows about 11.1% coverage.
With the default threshold, `warn` keeps 30 and `mask` produces a missing value.
A fully covered seven-day window with no records has a count of zero. Coverage
is evaluated for the source as a whole, so `mask` applies to every cell in that
cutoff and window. It applies only to rolling counts from configured point-event
sources, leaving their cumulative counts, density and recency, as well as target
history, labels, weather and production forecasts under their existing rules.

`outputs/reports/<city>/monthly_parameters.json` records the window boundaries,
confirmed days and fraction, evidence, threshold, and action in
`source_window_coverage`. The `.features.json` registry identifies features and
interactions that can carry coverage masks. Monthly evaluation and ablation pass
their missing values to the existing model pipelines, which learn median
imputation from the training split. Features without observed training values
are skipped by the imputer. Saved monthly tables retain the original missing
values. Rebuild **Monthly** after changing the policy, then rerun evaluation or
ablation.

## Availability and evaluation conditions

Event records must occur by the information cutoff. When `available_at_column`
is configured, a record must also have a known availability timestamp no later
than that cutoff. Missing availability is excluded; malformed dates and missing
declared columns fail rather than silently admitting records. Full cutoff days
use the existing calendar-boundary convention. Normalize compatible time zones
before running; automatic timezone reconciliation is not provided.

Point assets with declared availability are filtered at every cutoff. Without
it, they are explicitly treated as static inventories. Availability represents
first knowledge, not removal dates, versioned corrections or a full bitemporal
database. The target pipeline, core assets and weather provider retain their
documented temporal assumptions; per-record availability applies to explicitly
registered point sources.

Target history and calendar variables are always included. Point-source variables
are registered by their generators, and weather variables are registered from
the weather provider output. All-source monthly evaluation uses every registered
predictor.
Ablations include only variables whose entire dependency set is present:

- `target_only`: target history and calendar variables.
- `add_<source>`: fixed predictors plus one source.
- `without_<source>`: all sources except one, including removal of dependent interactions.
- `all_sources`: every registered variable.

Identical feature selections execute once, retaining the first generated name.
With two optional sources, add-one and leave-one-out selections coincide. No
exhaustive powerset search is performed. With N independent groups the default
strategies request at most 2N + 2 distinct selections before deduplication.

Every experiment uses the same table rows, targets, cutoffs, purged temporal
split, estimators and preprocessing. Missing optional measurements never drop
rows. The monthly heuristic is built from target history without optional
assets and remains identical across experiments.
The trained-model comparisons measure conditional predictive utility, not
causality or an additive attribution of value to correlated sources.

## Reports

Monthly tables, evaluation summaries and ablation outputs use the standard city
artifact paths and manifests. Explicit path overrides remain supported. There is
no alternate output namespace, automatic archive layer or compatibility branch
for previous development runs. Outputs are atomically replaced when the selected
workflow is rebuilt; inspecting status does not rebuild anything.

The ablation output directory includes `source_ablation_plan.json` with feature
lists, provenance and evaluation dates. Monthly CSVs retain explicit metric
aggregation names and per-cutoff details.

## Dashboard workflow

From a city, upload additional inputs through **Add dataset**, selecting
**Auxiliary events** or **Point assets**, then complete their column mapping.
Open **Sources and ablation** beside the dataset adapters to:

- Add, edit or remove independently identified sources and select their datasets.
- Choose day windows, event date columns and optional availability columns.
- Define products or ratios using registered feature names, including chained interactions.
- Select target-only, add-one-source, leave-one-source-out and all-source strategies.
- Preview distinct experiments and their selected variables before saving.

Preview validates bounded normalized samples and uses the same feature definitions
and dependency selection as the monthly engine. It does not train models or
write configuration. Saving updates only the source settings in the city YAML;
other city settings and dataset adapters remain intact. Unknown columns, pending
mappings, invalid source IDs, incompatible contracts and unregistered interaction
inputs are rejected without replacing the configuration. Saving is blocked while
a city job is queued or running. Full input validation remains part of execution.

After saving, return to the city and run **Build monthly feature table**,
**Run monthly evaluation** and/or **Run ablation**. Existing manifest checks mark
affected artifacts stale; saving does not launch workflows or alter output files.

Dashboard validation: **111 tests passed** in 76.679 seconds, including source
preview/save/reload/removal, two independent auxiliary sources, asset selection,
availability columns, interaction dependency closure, pending mappings, invalid
edits without writes, auxiliary upload contracts and active-job edit rejection.
The new JavaScript passed `node --check`; `git diff --check` passed. HTTP rendering
and API behavior were tested through Flask's test client.

## Scope and validation

This implementation reuses point-event counts, densities and recency, point-asset
counts and densities, and explicit products/ratios. It adds no geometry families,
forecast algorithms, risk assessment, automatic feature discovery or model
selection. Temporal measurements, nearest distances, arbitrary aggregations and
automatic interaction searches are outside this extension.

`tests/test_source_features.py` exercises availability, empty sources, CRS
conversion, dependency closure, configuration validation, target-only predictors,
manifest invalidation, and a native-estimator workflow with two
independent auxiliary event sources and two asset inventories. All fixtures and
reports are isolated in temporary directories; this validates integration, not
predictive improvement on real city data.

Fresh-contract validation: **107 tests passed** in 70.725 seconds with the existing
`urban-risk-kit` environment and single-thread limits. `git diff --check` passed.
Tests of the removed compatibility adapters and automatic archives were replaced
with checks that only registered target/calendar predictors enter target-only
runs. Existing development outputs were not regenerated or deleted.

