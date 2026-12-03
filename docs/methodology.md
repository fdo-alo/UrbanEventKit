# Methodology and validation

This description follows the current functions in `grid.py`, `features.py`, `modeling.py`, `forecasting.py`, and `forecast_validation.py`. Reported results should include the city, sources, cutoff, horizon, cell size, version, and evaluation population. No performance figures are presented without an identified evaluation run.

## Three distinct products

| Product | Question | Output type |
| --- | --- | --- |
| Heuristic grid (`grid`) | Which cells does a fixed formula prioritize from history? | Index and relative category |
| Forecast (`forecast`) | How many events are estimated per cell in the future window? | Estimated count and ranking |
| Evaluation (`baseline`, `forecast_validation`, experiments) | How did a rule or model perform against subsequent observations? | Metrics for defined windows and scopes |

Generating a prediction does not demonstrate its quality. The temporal baseline evaluates historical rankings and does not train the production forecaster. Experimental monthly holdouts are another evaluation, with their own outputs and aggregations.

## Data, geometry, and grid

Each source is adapted to a canonical schema. Events require an identifier, date, type, provenance, and geometry; point assets are optional. The city boundary must be polygonal. Preparation applies declared filters and cleanup rules, constructs or interprets geometries, validates contracts, removes invalid geometries, applies bounds when configured, and reprojects to the analysis CRS.

The grid is generated in a projected CRS and clipped to the polygonal boundary. `cell_size` uses that CRS's units; 500 means 500 meters only if the units are meters. Boundary intersections may have much smaller areas than the original cell. They are retained and `city_coverage_fraction` is recorded.

Spatial assignment uses the `within` predicate: a point exactly on an edge may remain unassigned. Validation reports events outside the saved grid. Review the difference between the source's temporal population and events actually assigned, as well as coordinates rejected during preparation.

Available features include historical and recent counts (1, 3, and 5 years), densities, and recency; with assets, asset counts, asset density, and events per asset are added. Recent feature windows are expressed in days (`365`, `365*3`, etc.); they are not all calendar-year intervals. The effective forecast feature list is saved in its JSON.

## Heuristic index

`add_baseline_priority_score()` combines components normalized using min–max scaling within the analyzed grid. Recency and days per event use an inverse scale so higher frequency or greater temporal proximity increases priority.

| Component | Weight before normalization by the sum |
| --- | --- |
| Total historical count | 0.25 |
| Count over the last 3 years | 0.20 |
| Count over the last year | 0.15 |
| Recent 3-year frequency | 0.20 |
| Recent 1-year frequency | 0.10 |
| Recency of the latest event | 0.05 |
| Events per asset, if that feature exists | 0.05 |

The score is `sum(weight * component) / sum(present weights)`. Without assets, weights sum to 0.95 and are renormalized. The categories `very_low`, `low`, `moderate`, `high`, and `very_high` use thresholds of 0.2, 0.4, 0.6, and 0.8. These are index categories, not probabilities or physical hazard thresholds. Min–max scaling depends on the population: the same value does not guarantee comparability across cities or runs.

## Training the production forecast

`build_forecast()` uses monthly training cutoffs after a historical warm-up. By default, `forecast_history_months=12` determines the start of candidate cutoffs and `forecast_max_train_cutoffs=24` limits the number of most recent mature cutoffs. Warm-up does not mean that all earlier history is discarded from features.

A mature label is the future count for a cell-cutoff row whose complete target window has ended by the forecast's information cutoff. Only these rows are used for training. In addition to available historical features, the model includes sine and cosine of the cutoff month for seasonality. It does not require future weather or future auxiliary events.

The production model is a pipeline of median imputation and `HistGradientBoostingRegressor(loss="poisson")`, with `learning_rate=0.05`, `max_iter=300`, `max_leaf_nodes=15`, `min_samples_leaf=20`, `l2_regularization=0.1`, and `random_state=123`. If all labels are zero, it uses a constant-zero `DummyRegressor`. If no mature training window exists, it fails with an insufficient-history message.

Predictions are clipped at zero and checked for finiteness. `priority_rank` sorts counts from highest to lowest; ties use row order (`rank(method="first")`). `priority_fraction = priority_rank / number_of_cells`. Selecting `<= 0.10` can yield no cells in very small grids; it does not replace the Top-K selection rule used by metrics.

The model is refitted when a forecast rebuild runs; execution with a current manifest may reuse outputs. There is no persistent incremental training between versions.

## Temporal convention and leakage prevention

Date cutoffs include the entire day. Targets use half-open intervals `[start, end_exclusive)`. For example, a `2023-12-31` cutoff and a one-month horizon give the target `[2024-01-01, 2024-02-01)`. A 12-month horizon ends at `2025-01-01`, excluded; calendar functions account for the leap year.

If the latest event occurs on `2024-01-15`, the cutoff is normalized to that day and, with a one-month horizon, the window is `[2024-01-16, 2024-02-16)`. Actual dates are exported in every result. Explicit cutoffs with a non-midnight time may retain instant semantics in temporal utilities; the production forecast uses normalized days.

The main protections are:

- Build features for each cutoff using only its available history.
- Train only on labels whose horizon has ended by the information cutoff.
- In historical replay, truncate events to the cutoff before calling the same production forecaster.
- At inference, generate features without requiring future target columns.
- In monthly holdouts, require training labels to end by `monthly_train_end`.

The asset inventory is assumed static across cutoffs: the system does not reconstruct which infrastructure was actually known on each date. Current snapshots also do not automatically reproduce historical publication delays or retrospective revisions. These limitations restrict causal interpretation and the fidelity of a backtest to its original operational context.

## Prospective and retrospective validation

Prospective validation reads the **frozen grid of the selected forecast** and counts observations within its window. It does not rebuild its cells. It requires `forecast_observed_through`, a reviewed inclusive complete coverage date. Without it, or if it does not reach the window end, validation returns `pending` rather than inventing zero-event metrics.

The same workflow replays the forecaster, by default at the three latest eligible mature monthly cutoffs. The list can be configured with `forecast_backtest_cutoffs`. Each replay trains with truncated history and mature labels. Without configured confirmed coverage, the historical bound is inferred from the latest observed event and the report identifies **unverified completeness**.

Four rankings are compared over the same windows: the count forecast, heuristic, historical frequency, and recent frequency over the last year. The last two are rankings, not counts scaled to the future horizon.

## Metrics and aggregation

For counts, **MAE** is the mean of `abs(observed - estimated)` per cell. **Poisson deviance** penalizes count errors and floors predictions at `1e-12` for that metric. Both are reported for the forecast; they are not applied to the unitless heuristic score.

For rankings, given a Top-K cell budget:

- **Capture** = future events in selected cells / future events in the evaluation population.
- **Exported lift** = capture / requested `top_fraction` (for example, 0.10).

For example, capturing 30% of events with a 10% budget gives capture 0.30 and lift 3. The implementation selects `max(1, ceil(number_of_cells * top_fraction))` cells and divides capture by the requested fraction without adjusting the denominator for rounding. In small grids, the effective percentage may differ from the nominal value. Comparisons require the same horizon, population, and budget; consult `top_n_cells` for the effective selection.

| Report family | Aggregation and windows without events |
| --- | --- |
| `forecast_validation` | Equal weight per cutoff; capture/lift are undefined without events and those windows are excluded from their means |
| Experimental `monthly_mean_top_*` summaries | Top-K per cutoff and an equally weighted mean; the primary monthly comparison; windows without events retain 0 under the current contract |
| `monthly_weighted_top_*` | The same per-cutoff selections, weighted by future event volume |
| `global_top_*` | One ranking across pooled cell-cutoff rows; a different question from prioritizing each month |

Do not compare these families as if they were the same measure. Monthly summaries include `_by_cutoff.csv` details and the number of cutoffs without targets. Classification AUC and average precision use an explicit pooled scope. With overlapping horizons, the same incident may appear in targets for multiple cutoffs; pooled totals do not count unique incidents.

## Spatial sensitivity, benchmarks, and ablations

Optional [source-level experiments](source-experiments.md) keep the target history
and calendar fixed, vary registered source groups, and remove all interactions
depending on an excluded source. They reuse the same rows, target windows,
purged training split, estimators and preprocessing. Declared per-record
availability is applied before constructing each registered source's variables;
unknown declared availability is excluded. Each rolling event count also checks
the source's reviewed coverage intervals at that cutoff. The configured policy
can retain the observed count, mask it, or stop the monthly build. Masked
predictors and their dependent interactions retain missing values in the table.
Monthly models fit their imputers on the training split. Ablation differences
describe conditional predictive utility.

Forecast validation evaluates all cells and the subset with `city_coverage_fraction >= 0.01`, reranking the latter. This diagnoses sensitivity to tiny intersections; it does not prove that removing them improves the model. Unassigned events are reported separately.

Spearman correlation describes ranking similarity and does not replace comparison against targets. An improvement claim requires metrics over identical windows against the heuristic and frequencies. Experimental ablations compare available variable groups, such as weather or auxiliary events, and should be interpreted using their feature and cutoff tables rather than automatically extrapolating improvement to the production forecaster.

## Quality, bias, and scope

Preparation retains suspicious months and issues warnings. Seasonal checks compare months with the same month in previous years when sufficient history exists; these are descriptive diagnostics, not forecaster features. General identical-row removal is optional; consolidation of equivalent `24:00`/`00:00` representations requires matching identity and other attributes. Time zones are not inferred or corrected automatically.

Citizen and operational reports depend on participation, administrative coverage, system changes, and recording practices. Report density alone does not measure physical hazard. Sources may have delays, underreporting, or revisions; the latest event does not prove completeness. Count predictions are not calibrated probabilities, confidence intervals, or guarantees of where the next incidents will occur. The system does not calculate economic losses or comprehensive risk without an additional exposure and vulnerability model.
