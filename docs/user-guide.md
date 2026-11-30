# UrbanRiskKit user guide

UrbanRiskKit turns geospatial incident records into a priority grid and, when sufficient history is available, estimates of future counts. The dashboard supports configured cities without writing code; a Python installation is still required to start the local server.

See also [architecture](architecture.md), [methodology](methodology.md), and [troubleshooting](troubleshooting.md).

## Installation and first use

You need **Python 3.11 or later**, write access to the project, and space for sources, GeoPackages, and historical versions. Installation and remote downloads require a connection; local file analysis and the forecast map can work offline.

From PowerShell, at the repository root:

```powershell
python --version
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe main.py
```

If `python --version` reports a version earlier than 3.11, use a compatible interpreter to create the environment; on Windows, `py -3.11 -m venv .venv` works if that version is installed. Subsequent commands assume an activated environment, or that you replace `python` with the path to its interpreter. On macOS/Linux, the environment executable is `.venv/bin/python`.

Open [the local dashboard](http://127.0.0.1:5000). Keep the server terminal open. To stop it, press **Ctrl+C**. To change the port:

```powershell
python main.py --web --port 5001
```

For terminal runs, specify a city and an action such as `--run-core` or `--steps`. The commands in this guide use the [San Francisco example](examples/san-francisco.md).

## Select a city and review its data

1. A fresh checkout has an empty **Cities** list. Select **Create city**, copy the [template](../config/cities/_template/datasets.yaml), or follow the [San Francisco example](examples/san-francisco.md). The dashboard lists city configurations from `config/cities/<city>/datasets.yaml`.
2. Check **Config valid / Config incomplete** and the adapters. If **mapping required** appears, complete **Map columns** and save the mapping.
3. In the workflow section, check both availability and output status. Disabled controls explain the outstanding requirements.
4. After preparing data, open **Data preparation**: check rows used, exclusions, dates, coordinates, duplicates, and suspicious months. Coverage warnings require a source review.

Point assets are optional. `event_only` uses incidents and `events_and_assets` incorporates an asset inventory. The San Francisco example analyzes recorded sewer service requests.

| Artifact state | Meaning and action |
| --- | --- |
| Missing | The output does not exist yet; run the stage |
| Partial | Required files or layers are missing; review the log and run again |
| Ready / Available | Outputs are available; for stages with manifests, check that they remain current |
| Stale | An output exists, but its provenance is no longer valid; run the stage again |

Artifact state and stage availability are separate concepts. Inspecting status does not recalculate outputs.

## Run the core analysis

On the city page, select the desired stages and click **Run selected**. The system adds dependencies whose outputs are not ready. For core analysis, run **Download datasets**, **Build intermediate data**, **Build risk grid**, and **Run temporal baseline**.

Follow the job state and log. The percentage measures progress between stages and does not predict remaining time. **Cancel job** stops the job; before reusing its outputs, check their state and run any outstanding stages. If the server closes during a job, it appears as `interrupted` after restart and can be run again, reusing valid stages.

Equivalent terminal commands:

```powershell
python main.py --city san_francisco --status
python main.py --city san_francisco --run-core
python main.py --city san_francisco --steps grid baseline
```

The core includes download, normalization, grid construction, and temporal ranking evaluation. Request future forecasting separately. Current stages are reused; selecting **Force rebuild / overwrite downloads** or using `--overwrite` forces selected stages and permits remote source downloads again. Routine runs do not need forcing.

## Generate and read a forecast

1. Open **Forecast map and validation** from the city page.
2. Click **Generate forecast** and inspect the job on the city page if detailed tracking is needed.
3. Once it finishes, reload the forecast page and check dates, currency, and diagnostics.
4. Hover over a cell to inspect its estimated count and priority.

```powershell
python main.py --city san_francisco --steps forecast
```

The map is an SVG of the saved grid, without a basemap or external mapping service. Darker shades indicate higher estimates; gray indicates zero. Colors are relative to the displayed output, not physical thresholds comparable across cities.

| Field | How to read it |
| --- | --- |
| `estimated_event_count` | Expected count for the cell and stated window; it may be fractional |
| `priority_rank` | Priority order; 1 is the highest estimate |
| `priority_fraction` | Rank divided by the number of cells; `<= 0.10` selects approximately the top 10% |
| `cutoff_date` | Information cutoff day used by the model |
| `forecast_start` | Inclusive start of the target window |
| `forecast_end_exclusive` | Exclusive end of the target window |
| `risk_score_baseline` | Heuristic priority index, without probability units |

For example, `estimated_event_count = 2.4` is an estimated mean count; **it does not mean a 2.4% probability**. Priority helps identify which cells to review first.

The forecast starts on the day after the latest observed incident, including mid-month. If records end in 2024, the forecast follows that 2024 cutoff. Always check the saved dates rather than assuming that the map predicts from today. The latest recorded incident also does not prove that the source is complete through that date.

## Check for new data and start the monitor

**Check new data** checks configured sources and updates preparation and forecasting when inputs have changed. Identical remote downloads allow current outputs to be retained. For local sources, update the configured file first; the monitor does not search for new files outside those paths.

Under **Automatic refresh**, choose an interval in seconds and click **Start automatic refresh**. The default is 300 and the dashboard minimum is 30. The monitor works while the dashboard server remains open, even if the browser tab closes. Start it again after restarting the server.

**Stop automatic refresh** prevents subsequent checks. To stop a check already queued or running, use **Cancel job** on the city page. A city with another active job may reject a cycle; check the monitor error and log before starting another job.

From the terminal, choose one of these modes:

```powershell
python main.py --city san_francisco --refresh-forecast
python main.py --city san_francisco --watch-forecast --poll-seconds 300
```

The first checks once; the second keeps checking and retries failed cycles until **Ctrl+C**. The CLI watcher requires a finite positive interval. These commands do not install an operating system service. The latest check result is saved in `outputs/reports/<city>/forecast_refresh.json`.

## Validate a saved forecast

1. Update and prepare available observations. To evaluate an earlier prediction after updating the forecast, select its archived version.
2. Under **Validate a saved forecast**, choose **Latest published forecast** or a historical version.
3. In **Observed data confirmed complete through (inclusive)**, enter only a complete coverage date verified with the source.
4. Click **Run validation and backtests**. Read the published prediction status and historical evaluations separately.

If full coverage of the entire window is not confirmed, prospective evaluation remains **pending**. Leaving the date empty does not declare zero incidents; if the YAML already contains `forecast_observed_through`, that configured value is used.

```powershell
python main.py --city san_francisco --steps forecast_validation
```

The CLI uses validation parameters from the YAML; it does not provide a dedicated flag for entering that date. This workflow requires a saved forecast and does not generate one automatically.

| Result | Interpretation |
| --- | --- |
| MAE | Mean absolute error per cell; lower is better |
| Poisson deviance | Count error; lower is better |
| Top-10% capture | Fraction of observed incidents captured in the top 10% of prioritized cells |
| Lift | Capture relative to a random selection with the same budget |
| Spearman vs heuristic | Ranking similarity; it does not establish predictive accuracy |

MAE and deviance are calculated for the count forecast. The heuristic and frequencies are compared as rankings. In this validation, capture and lift are undefined when there are no events. The second scope, `coverage_at_least_1pct`, excludes tiny intersections and reranks the subset to study sensitivity; the published grid is retained.

## Find and use output files

In the city artifact table, use **Copy path** and open the file in the file explorer, QGIS, or another compatible tool. The current interface offers result path copying; **Download city YAML** downloads the configuration.

| Default output | Purpose |
| --- | --- |
| `data_intermediate/<city>/intermediate.gpkg` | Normalized layers by dataset |
| `data_processed/<city>/risk_grid.gpkg` | Heuristic grid; usual layer name `risk_grid` |
| `data_processed/<city>/forecast.gpkg` | Geographic forecast; layer `forecast` |
| `outputs/reports/<city>/forecast.csv` | Forecast attributes without geometry |
| `outputs/reports/<city>/forecast.json` | Window, cutoff, model, features, and diagnostics |
| `outputs/reports/<city>/forecast_history/<run_id>/` | Preserved version containing `forecast.gpkg`, `forecast.csv`, and `report.json` |
| `outputs/reports/<city>/forecast_validation.json` and `.csv` | Prospective evaluation and historical replay |
| `outputs/reports/<city>/preparation/` | Input quality and coverage reports |
| `outputs/reports/<city>/monthly_parameters.json` | Effective monthly cutoffs and coverage decisions per rolling event window |

The YAML can override paths. The dashboard table shows effective paths. For GIS, open the GeoPackage and select the layer; for tables, open the CSV. Include the `run_id`, dates, and JSON when sharing a result.

## Advanced analyses

`baseline` evaluates rankings at historical cutoffs; cutoffs and horizons can be reviewed under **Temporal baseline options** or in the CLI:

```powershell
python main.py --city san_francisco --steps baseline --cutoff-start 2022-12-31 --cutoff-end auto --cutoff-frequency monthly --horizons 1 3
```

`supervised` generates a learning table. `monthly`, `monthly_evaluation`, and `ablation` are experimental: they build monthly features, evaluate models, and compare available variable groups. Availability depends on each city's data and parameters.

Use **Sources and ablation** to configure reviewed coverage periods and the
action for insufficient or unknown coverage. Rebuild **Monthly** after saving
the policy and read the coverage report before comparing results.
[Coverage settings and report](source-experiments.md#coverage-policies-for-rolling-event-counts)

```powershell
python main.py --city san_francisco --steps monthly_evaluation ablation
```

`--experiments` runs the core first and then the `ablation` plan; it does not run every monthly evaluation stage. Read [methodology](methodology.md) before comparing its CSVs with forecast validation outputs.

## Interpretation limits

An area with few reports may have underreporting, location errors, or lower use of the reporting channel. Estimates describe the phenomenon recorded by sources, not necessarily physical hazard, exposure, vulnerability, or economic loss. The asset inventory is treated as static. A generated forecast does not establish accuracy: validation and benchmarks assess it. Use outputs to support analysis and cross-check them against local evidence before making operational decisions.
