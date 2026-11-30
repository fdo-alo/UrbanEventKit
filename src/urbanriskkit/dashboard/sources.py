"""Review and validate monthly feature-source configuration for the dashboard."""
from copy import deepcopy

import pandas as pd

from urbanriskkit.experimental.source_features import STRATEGIES, source_specs, feature_catalog, ablation_sets


def editor_state(config):
    pipeline = config.get("pipeline", {})
    specs = {}
    try:
        specs = source_specs(config)
        names = list(feature_catalog(config))
    except (ValueError, KeyError, TypeError):
        names = []
    sources = []
    for key, value in pipeline.get("feature_sources", {}).items():
        source = {"id": key, **value}
        if "temporal_coverage" in specs.get(key, {}):
            source["temporal_coverage"] = specs[key]["temporal_coverage"]
        sources.append(source)
    return {
        "feature_names": names,
        "sources": sources,
        "interactions": pipeline.get("feature_interactions", []),
        "strategies": pipeline.get("source_ablation_strategies", [
            "target_only", "add_one_source", "leave_one_source_out", "all_sources"]),
        "datasets": [{"id": key, "schema": value.get("schema"),
                      "pending": value.get("mapping_status") == "pending"}
                     for key, value in config.get("datasets", {}).items()
                     if value.get("schema") in {"risk_events", "auxiliary_events", "asset_points"}],
    }


def review_sources(config, payload):
    """Return a candidate and experiment preview without writing or training."""
    if not isinstance(payload, dict) or not isinstance(payload.get("sources"), list):
        raise ValueError("Sources must be a list.")
    candidate = deepcopy(config)
    sources = {}
    for item in payload["sources"]:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            raise ValueError("Each source requires an identifier.")
        source = item["id"]
        if source in sources:
            raise ValueError(f"Duplicate source identifier: {source}")
        sources[source] = {key: value for key, value in item.items() if key != "id"}
    strategies = payload.get("strategies")
    if not isinstance(strategies, list) or not strategies or any(not isinstance(s, str) or s not in STRATEGIES for s in strategies):
        raise ValueError("Select at least one ablation strategy.")
    pipeline = candidate.setdefault("pipeline", {})
    pipeline.update(feature_sources=sources, feature_interactions=payload.get("interactions", []),
                    source_ablation_strategies=strategies)
    specs = source_specs(candidate)
    from urbanriskkit.dashboard.mapping import read_source_sample
    from urbanriskkit.cleaning import normalize_dataset
    from urbanriskkit.validation import validate_dataset
    for source, spec in specs.items():
        for name in spec["datasets"]:
            adapter = candidate["datasets"][name]
            if adapter.get("mapping_status") == "pending":
                raise ValueError(f"Map dataset {name} before selecting it as a source.")
            sample = normalize_dataset(read_source_sample(adapter, sample_size=100), adapter)
            validate_dataset(sample, adapter["schema"])
            columns = ([spec.get("date_column", "event_date")] if spec["type"] == "point_events" else [])
            if spec.get("available_at_column"):
                columns.append(spec["available_at_column"])
            for column in columns:
                if column not in sample:
                    raise ValueError(f"Source {source}: normalized column {column} is missing in {name}.")
                pd.to_datetime(sample[column], errors="raise")
    registry = feature_catalog(candidate)
    experiments = ablation_sets(registry, strategies)
    return candidate, {"features": registry, "experiments": experiments,
                       "source_count": len(specs), "experiment_count": len(experiments)}
