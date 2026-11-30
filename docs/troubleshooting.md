# Troubleshooting

## Source refresh fails with a connection reset

`WinError 10054` during **Refresh forecast sources** means a remote download
connection was reset. It does not by itself indicate a model training failure.
Check the saved forecast report and forecast manifest separately: a preceding
forecast stage may already have completed successfully.

Downloads retry connection failures and timeouts up to three times. Partial
responses are discarded before retrying. If every attempt fails, the refresh
reports failure and leaves that source's existing local file unchanged. It does
not claim the source was updated or validated as current. Retry refresh later.
For experiments with already downloaded inputs, select **Generate future
forecast** without **Refresh forecast sources** and leave force-download disabled.

Set `pipeline.forecast_refresh_remote: false` to reuse existing snapshots and
download only missing files. Local changes still rebuild stale preparation and
forecasts. The default, `true`, checks remote snapshots. Refresh reports distinguish
`reuse_existing_files` from `check_remote` and record whether remote updates were
checked. Reusing a snapshot does not establish that it is current or complete.

Start with the job log, city status, and preparation reports. From the root:

```powershell
python main.py --city my_city --status
```

## Installation and startup

| Symptom | Check and resolution |
| --- | --- |
| An old Python version is used | Run `python --version`; the project requires >=3.11. Create the environment with a compatible interpreter |
| `ModuleNotFoundError: urbanriskkit` | Install the project with the same interpreter that will run it: `python -m pip install -e .` |
| Geospatial library installation error | Check Python, architecture, and the environment's GeoPandas/GDAL dependencies; avoid mixing binaries from different environments |
| Port 5000 is occupied | Start `python main.py --web --port 5001` and open that port |
| `--city` does not run the analysis | Add `--run-core` or `--steps`; without an action, the dashboard starts |
| The city list is empty after installation | Create a city or copy the template or San Francisco example to `config/cities/<city>/datasets.yaml` |

## Data and configuration

| Symptom | Check and resolution |
| --- | --- |
| Incomplete city or disabled workflows | Check `status: draft`, `mapping_status`, roles, displayed requirements, and `enabled_workflows` |
| A source without a URL is missing | Place the file at `local_path`; downloading does not create missing local sources |
| A remote URL fails | Check the log and whether the provider changed the resource; update `source_url` and review the downloaded format |
| A filter column does not exist | `row_filters` runs before `column_map`; use the original source column name |
| A required canonical column is missing | Check the original → canonical direction of `column_map`, the schema, and justified constants |
| Many dates are invalid | Review `date_formats` and the actual format; do not assume day/month order |
| Coordinates are outside the area or many records are excluded | Check swapped longitude/latitude, source CRS, bounds CRS, and filters; inspect `preparation/` |
| A JSON file cannot be loaded | In the geographic flow, JSON must contain compatible GeoJSON |
| Upload is too large | The HTTP maximum is 256 MiB per request; configure large local files and their adapters |
| Repeated IDs remain | They may be legitimate distinct records; review attributes and timestamps before deduplicating |
| Empty or suspicious month warnings | Check coverage and system changes with the provider; the system retains those periods |
| The monthly build warns, masks values, or stops on window coverage | Check the source policy and reviewed periods under **Sources and ablation**. The job log identifies failures and successful builds record all assessments in `monthly_parameters.json` |

## Jobs and currency

| Symptom | Check and resolution |
| --- | --- |
| A file exists but is `Stale` | Review the manifest and code/configuration/input changes; run the stage again without manually deleting data |
| `Partial` after failure or cancellation | Read the log and rebuild affected stages; do not interpret partial files as current |
| A city has an active job | Wait or use **Cancel job** before requesting another; also check the monitor |
| Conflict between cities | Check that they do not share artifact paths |
| A job is `interrupted` after restart | Run it again; the plan reuses current dependencies |
| Execution does not change files | A valid manifest may have been reused; check the log. Force only if rebuilding is required |
| The artifact table does not download a GPKG | Use **Copy path** and open the file in a GIS tool; the interface's download action is for YAML |

## Forecast and validation

| Symptom | Check and resolution |
| --- | --- |
| Insufficient history for forecasting | Add history or review `forecast_history_months` and the horizon; at least one complete training target is required |
| A forecast is dated years ago | It starts after the latest observed day; update sources if a more recent cutoff is needed |
| The forecast contains only zeros | Check whether training labels are all zero and the report indicates `constant_zero`; verify spatial assignment and coverage |
| No map appears | Generate a forecast and check the GPKG and `forecast` layer; the map appears on the dedicated page |
| Validation is `pending` | Confirm complete coverage of the entire window and provide the inclusive date; do not substitute the latest event date |
| The date is empty but validation is evaluated | Check whether the YAML contains `forecast_observed_through`, which still applies |
| Validation fails because the forecast is missing | Run `forecast` first or select an existing archived version |
| No evaluable backtests | Review history, warm-up, horizon, and explicit cutoffs; not every series contains enough mature windows |
| High correlation with the heuristic | This indicates similar rankings; consult metrics against observations to assess improvement |
| Unusual metrics for small cells | Review `small_cell_diagnostics` and compare `all_cells` and `coverage_at_least_1pct` scopes |
| Monthly metrics differ from forecast validation | Compare scopes, windows, aggregation methods, and handling of cutoffs without events; see methodology |

## Automatic refresh

The monitor requires the server to remain running. If the server restarts, enable it again. For local files, update the configured path; for remote files, the provider must publish new content at the configured URL. An identical remote file preserves current outputs.

Review `outputs/reports/<city>/forecast_refresh.json`, monitor state, and the latest job log. The dashboard requires integer intervals of at least 30 seconds; the CLI watcher accepts finite positive intervals. If the previous cycle or another city job is still active, the next request may be rejected.

To stop scheduling checks, use **Stop automatic refresh**. To stop an admitted job, use **Cancel job**. The refresh lock is released when the process ends; the presence of `forecast_refresh.lock` alone does not mean a lock is active. Do not delete that file to try to interrupt a cycle.
