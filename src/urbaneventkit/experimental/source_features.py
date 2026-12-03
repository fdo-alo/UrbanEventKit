"""Configuration-driven point-source features and dependency-aware ablations.

The target history and calendar remain fixed. Source membership is explicit;
no predictor is inferred from arbitrary columns in a supervised table.
"""
from __future__ import annotations

import re

import geopandas as gpd
import pandas as pd

from urbaneventkit.date_boundaries import cutoff_reference_time
from urbaneventkit.experimental.coverage import assess_window_coverage, normalize_coverage_policy
from urbaneventkit.grid import count_points_in_grid


STRATEGIES = {"target_only", "add_one_source", "leave_one_source_out", "all_sources"}

TARGET_HISTORY_COLUMNS = (
    "event_count", "event_count_1y", "event_count_3y", "event_count_5y",
    "event_density", "days_since_last_event", "days_per_recent_event_1y",
    "days_per_recent_event_3y",
)
CALENDAR_COLUMNS = ("cutoff_month", "cutoff_quarter", "is_wet_season", "is_dry_season")


def source_specs(config):
    """Validate and normalize optional experimental sources without loading data."""
    pipeline = config.get("pipeline", {})
    sources = pipeline.get("feature_sources", {})
    if not isinstance(sources, dict):
        raise ValueError("pipeline.feature_sources must be a mapping.")
    result = {}
    for source, original in sources.items():
        if not isinstance(source, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", source):
            raise ValueError("Feature source IDs must use lowercase letters, digits and underscores.")
        if source in {"target", "weather"}:
            raise ValueError(f"Reserved feature source ID: {source}")
        if not isinstance(original, dict):
            raise ValueError(f"Feature source {source} must be a mapping.")
        spec = dict(original)
        unknown = set(spec) - {"type", "dataset", "datasets", "windows_days", "date_column",
                               "available_at_column", "temporal_coverage"}
        if unknown or ("dataset" in spec and "datasets" in spec):
            raise ValueError(f"Feature source {source}: unknown settings or conflicting dataset selectors: {sorted(unknown)}")
        kind = spec.get("type")
        expected = {"point_events": {"events", "auxiliary_events"},
                    "point_assets": {"asset_points"}}.get(kind)
        if expected is None:
            raise ValueError(f"Unsupported point source type: {kind}")
        names = spec.get("datasets", [spec["dataset"]] if "dataset" in spec else [])
        if not isinstance(names, list) or not names or any(not isinstance(n, str) for n in names):
            raise ValueError(f"Feature source {source} requires dataset or datasets.")
        if len(set(names)) != len(names):
            raise ValueError(f"Duplicate datasets in feature source {source}.")
        for name in names:
            if config.get("datasets", {}).get(name, {}).get("schema") not in expected:
                raise ValueError(f"Feature source {source}: missing or incompatible dataset {name}.")
        windows = spec.get("windows_days", [30, 90, 365])
        if not isinstance(windows, list) or any(type(w) is not int or w <= 0 for w in windows):
            raise ValueError(f"Feature source {source}: windows_days must contain positive integers.")
        if len(set(windows)) != len(windows):
            raise ValueError(f"Feature source {source}: duplicate windows_days.")
        for key in ("date_column", "available_at_column"):
            if key in spec and (not isinstance(spec[key], str) or not spec[key]):
                raise ValueError(f"Feature source {source}: invalid {key}.")
        if "temporal_coverage" in spec:
            if kind != "point_events":
                raise ValueError(f"Source {source}: temporal_coverage applies only to point events.")
            spec["temporal_coverage"] = normalize_coverage_policy(spec["temporal_coverage"], source)
        result[source] = {**spec, "datasets": names, "windows_days": windows}
    strategies = pipeline.get("source_ablation_strategies", sorted(STRATEGIES))
    if not isinstance(strategies, list) or not strategies or any(not isinstance(s, str) or s not in STRATEGIES for s in strategies):
        raise ValueError("Invalid source_ablation_strategies.")
    interactions = pipeline.get("feature_interactions", [])
    if not isinstance(interactions, list):
        raise ValueError("feature_interactions must be a list.")
    if interactions and not sources and not config.get("weather", {}).get("daily_summaries"):
        raise ValueError("feature_interactions requires feature_sources or weather.")
    for interaction in interactions:
        if not isinstance(interaction, dict) or interaction.get("operation", "product") not in {"product", "ratio"}:
            raise ValueError("Interactions support product or ratio.")
        if not re.fullmatch(r"[a-z][a-z0-9_]*", str(interaction.get("name", ""))):
            raise ValueError("Interactions require a safe feature name.")
        inputs = interaction.get("inputs")
        if not isinstance(inputs, list) or len(inputs) != 2 or any(not isinstance(c, str) for c in inputs):
            raise ValueError("Interactions require two registered input features.")
    return result


def load_sources(config, path):
    result = {}
    for source, spec in source_specs(config).items():
        frames = [gpd.read_file(path, layer=name) for name in spec["datasets"]]
        if any(frame.crs != frames[0].crs for frame in frames):
            raise ValueError(f"Source {source} layers must have matching CRS.")
        result[source] = gpd.GeoDataFrame(pd.concat(frames, ignore_index=True),
                                         geometry="geometry", crs=frames[0].crs)
    return result


def _visible(frame, spec, cutoff):
    """Unknown declared availability is unavailable; invalid timestamps fail closed."""
    frame = frame.copy()
    if "available_at_column" in spec:
        column = spec["available_at_column"]
        if column not in frame:
            raise ValueError(f"Missing availability column: {column}")
        available = pd.to_datetime(frame[column], errors="raise")
        frame = frame.loc[available.notna() & (available <= cutoff)].copy()
    return frame


def add_source_features(grid, frame, source, spec, cutoff, *, coverage_records=None):
    """Add counts, densities, window counts and recency for one point source."""
    cutoff_date = cutoff
    cutoff = cutoff_reference_time(cutoff)
    frame = _visible(frame, spec, cutoff)
    if frame.crs is None or set(frame.geom_type.dropna()) - {"Point", "MultiPoint"}:
        raise ValueError(f"Source {source} requires point geometry and CRS.")
    # MultiPoints are not expanded: match existing point assignment semantics.
    frame = frame.to_crs(grid.crs)
    registry = point_feature_registry(source, spec)
    prefix = f"source_{source}"
    if spec["type"] == "point_events":
        date = spec.get("date_column", "event_date")
        if date not in frame:
            raise ValueError(f"Missing event date column: {date}")
        frame[date] = pd.to_datetime(frame[date], errors="raise")
        frame = frame.loc[frame[date].notna() & (frame[date] <= cutoff)].copy()
    count = f"{prefix}_count"
    grid = count_points_in_grid(grid, frame, count)
    density = f"{prefix}_density"
    grid[density] = grid[count].div(grid.area_sq_km.where(grid.area_sq_km > 0)).fillna(0)
    if spec["type"] == "point_events":
        end = cutoff + pd.Timedelta(nanoseconds=1)
        policy = spec.get("temporal_coverage", {})
        for days in spec["windows_days"]:
            name = f"{prefix}_count_{days}d"
            start = end - pd.Timedelta(days=days)
            assessment = assess_window_coverage(source, cutoff_date, start, end, policy)
            if coverage_records is not None:
                coverage_records.append(assessment)
            action = assessment["applied_action"]
            if action == "error":
                raise ValueError(
                    f"Source {source}: temporal coverage is {assessment['status']} for the {days}-day "
                    f"window at {assessment['cutoff']} (coverage fraction {assessment['coverage_fraction']}, "
                    f"required {assessment['min_coverage']}). Review the declared coverage periods."
                )
            if action == "mask":
                grid[name] = float("nan")
            else:
                grid = count_points_in_grid(grid, frame.loc[frame[date] >= start], name)
        name = f"{prefix}_days_since_last"
        joined = gpd.sjoin(frame[[date, "geometry"]], grid[["grid_id", "geometry"]], predicate="within")
        latest = joined.groupby("grid_id")[date].max()
        if latest.empty:
            grid[name] = float("nan")
        else:
            grid[name] = (cutoff - grid.grid_id.map(latest)).dt.total_seconds() / 86400
    return grid, registry


def base_registry(table):
    """Register target-history and calendar predictors, excluding future labels."""
    return {column: {"sources": [], "operation": "calendar" if column in CALENDAR_COLUMNS else "target_history"}
            for column in (*TARGET_HISTORY_COLUMNS, *CALENDAR_COLUMNS) if column in table}


def feature_catalog(config):
    """Describe the same generators and interaction dependencies before execution."""
    registry = base_registry([*TARGET_HISTORY_COLUMNS, *CALENDAR_COLUMNS])
    for source, spec in source_specs(config).items():
        registry.update(point_feature_registry(source, spec))
    if config.get("weather", {}).get("daily_summaries"):
        from urbaneventkit.weather import _empty_weather_summary
        registry.update({c: {"sources": ["weather"], "operation": "weather_summary"}
                         for c in _empty_weather_summary() if c not in registry})
    _, registry = add_interactions(pd.DataFrame(columns=registry, dtype=float), registry,
                                   config.get("pipeline", {}).get("feature_interactions", []))
    return registry


def point_feature_registry(source, spec):
    prefix = f"source_{source}"
    registry = {f"{prefix}_count": {"sources": [source], "operation": "count"},
                f"{prefix}_density": {"sources": [source], "operation": "density"}}
    if spec["type"] == "point_events":
        registry.update({f"{prefix}_count_{days}d": {
            "sources": [source], "operation": "count", "window_days": days}
            for days in spec["windows_days"]})
        if spec.get("temporal_coverage", {}).get("action") == "mask":
            for days in spec["windows_days"]:
                registry[f"{prefix}_count_{days}d"]["coverage_masked"] = True
        registry[f"{prefix}_days_since_last"] = {"sources": [source], "operation": "recency"}
    return registry


def add_interactions(table, registry, interactions):
    table = table.copy()
    registry = dict(registry)
    for spec in interactions:
        name = spec["name"]
        inputs = spec["inputs"]
        if name in table or any(c not in registry or c not in table for c in inputs):
            raise ValueError(f"Interaction {name}: collision or unregistered input.")
        left, right = (table[c] for c in inputs)
        operation = spec.get("operation", "product")
        table[name] = left * right if operation == "product" else left.div(right.where(right != 0))
        registry[name] = {"sources": sorted({s for c in inputs for s in registry[c]["sources"]}),
                          "operation": operation, "inputs": inputs}
        if any(registry[column].get("coverage_masked") for column in inputs):
            registry[name]["coverage_masked"] = True
    return table, registry


def ablation_sets(registry, strategies=None):
    """Select features by their complete dependency sets, deduplicating experiments."""
    sources = sorted({s for metadata in registry.values() for s in metadata["sources"]})
    strategies = strategies or ["target_only", "add_one_source", "leave_one_source_out", "all_sources"]
    candidates = []
    if "target_only" in strategies:
        candidates.append(("target_only", set()))
    if "add_one_source" in strategies:
        candidates.extend((f"add_{source}", {source}) for source in sources)
    if "all_sources" in strategies:
        candidates.append(("all_sources", set(sources)))
    if "leave_one_source_out" in strategies:
        candidates.extend((f"without_{source}", set(sources) - {source}) for source in sources)
    result, seen = {}, set()
    for name, included in candidates:
        columns = [c for c, metadata in registry.items() if set(metadata["sources"]) <= included]
        signature = tuple(columns)
        if columns and signature not in seen:
            result[name] = columns
            seen.add(signature)
    return result


def registry_path(config):
    from urbaneventkit.pipeline_config import get_pipeline_path
    return get_pipeline_path(config, "monthly_supervised_csv").with_suffix(".features.json")


def read_registry(config, table):
    """Require metadata matching the saved table; never guess source membership."""
    import json
    from urbaneventkit.manifests import identity
    from urbaneventkit.pipeline_config import get_pipeline_path
    metadata = json.loads(registry_path(config).read_text(encoding="utf-8"))
    if metadata["table_identity"] != identity(get_pipeline_path(config, "monthly_supervised_gpkg")):
        raise ValueError("Feature registry does not match the monthly table; rebuild monthly.")
    if metadata["sources"] != source_specs(config) or metadata.get("interactions", []) != config.get("pipeline", {}).get("feature_interactions", []):
        raise ValueError("Feature configuration changed; rebuild monthly.")
    registry = metadata["features"]
    if not registry or any(column not in table for column in registry):
        raise ValueError("Feature registry contains missing columns; rebuild monthly.")
    return registry
