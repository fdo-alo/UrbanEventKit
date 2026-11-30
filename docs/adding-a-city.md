# Adding a city

UrbanRiskKit separates canonical contracts from source adapters: adding another city normally requires data and YAML, not another pipeline. First define the recorded phenomenon, temporal coverage, geometry, and geographic boundary. Having a URL or CSV does not guarantee that the data supports forecasting.

## Option A: dashboard

1. Start `python main.py` and open **Create city**.
2. Enter a name and a unique identifier using lowercase letters, numbers, hyphens, or underscores.
3. Supply a valid Polygon/MultiPolygon boundary with a CRS, in GeoJSON or GeoPackage format. `.json` files must contain GeoJSON.
4. Supply incidents with dates and locations in CSV, GeoJSON, or GeoPackage format. Add point assets if a verified inventory exists.
5. Review the projected CRS: a local UTM zone is estimated if none is entered.
6. Create the city and complete **Map columns** for events and, if included, assets. Review geometry, types, dates, and the normalized preview before saving.
7. Confirm that no mappings remain pending. The generated YAML remains blocked for workflows until required mappings are complete.
8. Run preparation and grid construction; review coverage and exclusions before requesting evaluation or forecasting.

The interface keeps the YAML in `config/cities/<city>/datasets.yaml` and sources in `data_raw/<city>/`. **Download city YAML** exports the configuration, but does not automatically package local sources. The configured HTTP upload limit is 256 MiB per request; for large files, prepare them at local paths and configure their adapters.

To add data later, use **Add dataset** on the city page and review its mapping with **Map columns**. Adding a source does not automatically assign it to an analysis role. When adding assets, **Use this dataset as the analysis assets** allows explicit assignment.

## Option B: YAML

1. Copy [the template](../config/cities/_template/datasets.yaml) to `config/cities/<city>/datasets.yaml`. Git ignores the copy. Use the [San Francisco example](examples/san-francisco.md) to see a city with remote sources and monthly experiments.
2. Change `city`, the name, CRSs, boundary, and all input/output paths; avoid pointing to another city's outputs.
3. Configure adapters following [the reference](configuration.md). If there is no asset inventory, remove its example dataset, use `assets: null`, and set `feature_profile: event_only`.
4. Assign `pipeline.dataset_roles.events` to the actual dataset key. For annual partitions, use a composed role and check for overlapping records.
5. Adjust cell size and temporal parameters to coverage. For monthly event sources, declare reviewed intervals and select a [coverage policy](source-experiments.md#coverage-policies-for-rolling-event-counts). If using `enabled_workflows`, include the desired stages and dependencies.
6. Keep the city as `status: draft` with `draft_reason` while sources are not ready. Remove that marker once the configuration has been reviewed.

Checks from the root, replacing `my_city` with your chosen identifier:

```powershell
python main.py --city my_city --status
python main.py --city my_city --steps intermediate
python main.py --city my_city --steps grid baseline
python main.py --city my_city --steps forecast
```

You can also specify a file explicitly:

```powershell
python main.py --config config/cities/my_city/datasets.yaml --steps grid
```

## Review criteria

Review longitude/latitude correspondence, the actual CRS, projected CRS units, null or ambiguous dates, repeated identifiers, system changes, and monthly coverage. Filters use original columns; mapping and subsequent cleanup use canonical columns. Do not remove distinct records solely because they share an identifier or timestamp.

Confirm that incidents fall within the expected area and quantify exclusions in `preparation/`. A table sufficient to draw a grid may lack enough history to train a forecast. Generate the forecast first, then validate it while preserving its version; do not declare complete coverage solely from the latest incident.

When sources or rules change, outputs may become `Stale`. Rerun the relevant stages and review the new report before comparing results. To share the city, provide YAML, local data or access instructions, environment versions, and a description of the recorded phenomenon.
