# Adding a study area

1. Choose a stable slug for the `city` field and a projected analysis CRS
   suitable for shape and distance measurements in your region.
2. Copy the [configuration template](../config/cities/_template/datasets.yaml)
   to `config/cities/<slug>/datasets.yaml` in your own workspace. Supply a
   polygon boundary from the same geography as the observations.
3. Declare each event source, including its local path, input format, mapped
   IDs, dates, types, geometry, and source provenance. Provide downloaded files
   locally or use `source_url` for a remote snapshot. Assign the target sources
   to `pipeline.dataset_roles.events`. Use the `concat` form for compatible
   source or year partitions.
4. Use `feature_profile: event_only` and remove the assets role and adapter
   if you have no core asset inventory. For `events_and_assets`, supply point
   assets with a canonical ID and type. Optional experiment covariates have
   separate definitions under `pipeline.feature_sources`.
5. Run the `grid` plan and review preparation and coverage reports before
   requesting forecasts. Verify timestamps, duplicates, excluded rows, CRS,
   extent, and historical gaps. Confirm that remote snapshot row limits and
   coverage match the dates you plan to evaluate.

The [Python user guide](user-guide.md) shows how to inspect and run the plan.
The [configuration reference](configuration.md) explains source adapters,
validation, and regional path resolution.
