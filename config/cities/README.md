# City Configs

Each city should have its own config folder:

```text
config/cities/<city_slug>/datasets.yaml
```

The YAML is still the source of truth for adding a city. It can be edited
directly, or generated dataset by dataset from the dashboard's **Add dataset**
and **Map columns** flow. The UI always shows the proposed canonical mapping
and a normalized preview before it saves the adapter.

Copy the [tracked template](_template/datasets.yaml) or the
[San Francisco example](../../docs/examples/san-francisco.md) into a city folder.
Git ignores local city YAMLs. A city may use different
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
`event_only`. Monthly modeling can also run without assets or weather.
`enabled_workflows` controls which stages the dashboard can offer.

Temporal backtests are source-independent after the events dataset normalizes
to `event_date` and point geometry. Configure their generated cutoffs and
horizons under `pipeline.temporal_baseline_backtest`; scenarios without a
complete observed future window are skipped automatically. See the city
template for the available fields.

Declare optional monthly predictors under `pipeline.feature_sources`:

```yaml
pipeline:
  feature_sources:
    reports:
      type: point_events
      dataset: <auxiliary_events_dataset_key>
      windows_days: [30, 90]
      temporal_coverage:
        action: warn
        min_coverage: 1.0
```

`boundary` remains a required top-level dataset and must use the `boundary`
schema. Weather is optional and only used by experimental pipelines.
[Source configuration and coverage policies](../../docs/source-experiments.md)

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


## Adapter operation order and preparation reports

The adapter processes **read → source `row_filters` → `column_map` → canonical `drop_missing` / `drop_duplicates` → value maps and constants → source metadata → dates → geometry → schema coercion and numeric transformations → spatial cleanup → validation → export**. A filter must name the column that exists in the source, for example `Type`, even if `column_map` later renames it to `event_type`. Missing filter columns are errors, with the same guidance in the dashboard log/preview.

Optional `date_formats` maps canonical date columns to explicit formats; omission keeps automatic inference. Optional `csv_chunksize` enables early filtering per CSV block and `read_columns` limits loaded source columns (include every column needed by the adapter). Global normalization and deduplication still operate on the concatenated filtered data. Inspect heterogeneous column types before enabling blocks.

Preparation JSON reports distinguish configured exclusions, invalid required dates, invalid geometry, records outside configured bounds, exact duplicates and distinct records sharing an identifier. They also include temporal coverage and warnings; suspicious periods are retained. Monthly parameters and artifact paths can be omitted when coverage allows a valid automatic proposal; review the effective parameters in the dashboard and `monthly_parameters.json`.


## Calendar boundaries, midnight records, and exact duplicates

Date cutoffs (including midnight timestamps used as date cutoffs) represent the complete calendar day. Targets use half-open intervals: a 12-month target after `2023-12-31` is `[2024-01-01 00:00, 2025-01-01 00:00)`. Both 00:00 and 01:00 records belong to 2024, while the next January 1 belongs to the next annual target. Explicit non-midnight cutoffs retain instant semantics. Historical predictors use the same information boundary. Calendar-day boundaries preserve timezone-aware local days, including DST; the framework does not infer or change a source timezone.

Preparation reports include `timestamp_audit`: hourly counts, exact midnight records, January 1 counts at hours 00 and 01 by year, repeated timestamps, and identical rows remaining. Several legitimate incidents can have the same timestamp, and a repeated ID with a different hour requires source-specific review. Timestamps are never shifted automatically to conceal these differences.

To remove completely identical source rows automatically during normalization, opt in per dataset:

```yaml
drop_exact_duplicates: true
```

This runs after column mapping, before configured canonical cleanup and date parsing. It preserves different IDs and different timestamps; removal counts are included in `removed_configured_cleanup` and itemized in `removed_exact_duplicates`. Existing `drop_duplicates` remains available when the source contract defines a stronger identity key. Original files remain untouched.

Baseline reports now expose `target_end_exclusive`, `interval_convention`, `target_source_event_count`, `target_spatially_assigned_event_count`, and `target_unassigned_event_count` so temporal population changes can be distinguished from spatial exclusions. Monthly tables expose `future_window_end_exclusive` while preserving the existing date-valued `future_window_end`.

Results built under the previous midnight convention require rebuilding the affected tables and evaluations. Provenance checks mark them stale after this code change; inspecting status does not rebuild them.


### Equivalent `24:00` and next-day `00:00` records

Date normalization automatically accepts exact `24:00`, including zero seconds/fractions, as `00:00` on the following calendar day. For example, `31-12-2024 24:00` becomes `01-01-2025 00:00`. Date order still follows `date_formats` when configured; invalid values such as `24:01` remain invalid.

After date parsing and schema coercion, an event represented in both forms is automatically consolidated only when it has the same nonempty `event_id`, the same normalized `event_date`, and all other row values agree. The original canonical `00:00` row is kept. Different IDs, timestamps (including `01:00`), or conflicting attributes are preserved. This targeted correction needs no new YAML flag; general exact-row deduplication remains opt-in.

Preparation reports expose `normalized_24_hour_dates`, `removed_equivalent_midnight_rows`, `midnight_identity_conflict_groups`, and `remaining_repeated_identifiers_distinct_rows`. Removed aliases are a separate accounting category from configured cleanup. The dashboard shows normalization/removal counts and warns on conflicting records. Source files remain unchanged.


## Seasonal coverage checks and monthly Top-K reporting

Coverage compares a month with the same calendar month in up to seven **prior** years, excluding potentially partial first/last months. With at least three prior references, the anomaly threshold is six times the greater of scaled MAD, the square root of the reference median, and one record. This handles a zero MAD without treating every small change as anomalous. Recurrent seasonal peaks/lows are compared with their season; an exceptional July can still be flagged. With less seasonal history, only strong low-count checks against nearby months remain; no global-median high-count anomaly is asserted. Empty months still warn, and no suspicious period is discarded. JSON reports include `anomaly_detection`, per-period `anomaly_checks`, reference counts, median and method. These are descriptive data-quality checks, not forecasting features.

Monthly classification, regression and ablation summaries distinguish:

- `global_top_*`: select the Top-K across the complete pool of cell-cutoff observations.
- `monthly_mean_top_*`: select a separate Top-K within each monthly cutoff, then average capture/lift with equal weight for every cutoff. This is the primary monthly comparison, consistent with the frequency benchmark's per-cutoff evaluation.
- `monthly_weighted_top_*`: use those same per-cutoff selections, weighting captures by each cutoff's future event total.

Monthly summaries do not export ambiguous `top_*` columns or compatibility aliases. `global_top_k_scope`, `primary_top_k_scope`, `evaluation_cutoff_count` and `zero_target_cutoff_count` make the aggregation explicit. Zero-event cutoffs retain Capture=0 and Lift=0, matching existing benchmark conventions; their count is reported. Overlapping horizons can count one incident at several reference dates, so pooled totals are not unique incident counts. Classification AUC/AP retain pooled scope, explicitly marked by `classification_metric_scope`.

Each summary also has a sibling `<summary_stem>_by_cutoff.csv` containing the date, forecast horizon/end, model, Top-K budget, captured/total future events, capture and lift. Ablation detail additionally records the experiment and feature list. These outputs follow custom summary paths, are discovered in the dashboard, and are required/checked by workflow manifests. Ablation console comparisons now use monthly mean lift. No new YAML keys are required.

Monthly summary CSVs present `monthly_mean_top_*` immediately after model identity and the primary scope. No `primary_top_*` duplicate aliases are needed. Single-cutoff core evaluations retain their local `top_*` metrics, since there is only one evaluation cutoff; this is a separate output contract.
