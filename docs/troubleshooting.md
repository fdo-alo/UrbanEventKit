# Troubleshooting

| Symptom | Check |
| --- | --- |
| Python cannot import `urbaneventkit` | Run `python -m pip show urbaneventkit` with the same interpreter used to run the analysis. Install from the source directory if needed. |
| A source or output resolves to the wrong folder | Inspect the YAML location and the effective paths. An ancestor named `config` makes its parent the workspace. Otherwise paths are relative to the YAML directory. |
| A canonical field is missing | Check the source header and `column_map`. Source-side `row_filters` must use original input field names. See [Configuration](configuration.md). |
| No valid points survive | Review source CRS, coordinate order, analysis CRS, bounds and preparation counts. Inspect the normalized dates and geometry before extending the analysis period. |
| A remote snapshot times out or is truncated | Check the source URL and provider limits. A usable local snapshot can be supplied through `local_path`. Refresh can reuse it when `forecast_refresh_remote` is false. |
| Artifacts appear stale | Inspect the step state and manifest. Changed code, sources, configuration or upstream outputs can invalidate dependency manifests. Run the plan for the affected workflow. |
| Forecast or monthly evaluation lacks history | Check the dates in the normalized layer and coverage report. Review warm-up, horizons, mature labels, and holdout dates. |
| Prospective validation is pending | Confirm the observed source is complete through the target end date and review the selected run and configured completeness date. |
| Monthly feature values are missing | Review each source's availability column, declared coverage intervals, and `warn`, `mask`, or `error` policy in the coverage report. |
| A refresh cycle fails | Read `forecast_refresh.json` and verify data access. A same-area refresh is rejected while another process holds its refresh lock. |

For interpreting empty windows or comparing temporal results, see
[Methodology](methodology.md) and [Source experiments](source-experiments.md).
