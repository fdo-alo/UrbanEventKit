"""Workflow provenance. Large source identity uses path, size and nanosecond mtime."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import replace
from pathlib import Path

from urbanriskkit.pipeline_config import effective_artifact_paths, metrics_by_cutoff_path

DEPENDENCIES = {
    "forecast_validation": ("intermediate",), "forecast_refresh": (),
    "forecast": ("intermediate",),
    "download": (), "intermediate": ("download",), "grid": ("intermediate",),
    "baseline": ("intermediate",), "supervised": ("intermediate",),
    "monthly": ("intermediate",), "monthly_evaluation": ("monthly",), "ablation": ("monthly",),
}
OUTPUT_KEYS = {
    "forecast_validation": ("forecast_validation_csv", "forecast_validation_report"),
    "forecast_refresh": ("forecast_refresh_report", "forecast_report"),
    "forecast": ("forecast_gpkg", "forecast_csv", "forecast_report"),
    "intermediate": ("intermediate_gpkg",), "grid": ("processed_gpkg",),
    "baseline": ("temporal_baseline_gpkg", "temporal_baseline_csv"),
    "supervised": ("supervised_gpkg", "supervised_csv"),
    "monthly": ("monthly_supervised_gpkg", "monthly_supervised_csv"),
    "monthly_evaluation": tuple(f"monthly_temporal_holdout_{kind}_{suffix}" for kind in
                                ("classification", "regression") for suffix in ("gpkg", "metrics_csv")),
}


def atomic_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, indent=2, default=str, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def manifest_path(config, step):
    root = Path(config.get("_project_root", Path.cwd()))
    directory = root / "outputs" / "reports" / config.get("city", "city") / "manifests"
    return directory / f"{step}.json"


def identity(path):
    path = Path(path).resolve()
    if not path.is_file():
        return {"path": str(path), "missing": True}
    stat = path.stat()
    return {"path": str(path), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}


def _clean(value):
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items() if not k.startswith("_") and k not in
                {"display_name", "description", "enabled_workflows"}}
    if isinstance(value, list):
        return [_clean(v) for v in value]
    return value


def provenance(config, step, options=None):
    pipeline = config.get("pipeline", {})
    root = Path(config.get("_project_root", Path.cwd()))
    sources = [config.get("boundary", {}), *config.get("datasets", {}).values()]
    if step in {"download", "monthly", "monthly_evaluation", "ablation"}:
        sources.append(config.get("weather", {}).get("daily_summaries", {}))
    source_ids = [identity(root / item["local_path"]) for item in sources if item.get("local_path")]
    if step == "download":
        settings = [{k: item.get(k) for k in ("local_path", "source_url")} for item in sources]
    elif step == "intermediate":
        settings = {k: config.get(k) for k in ("datasets", "analysis_crs", "default_crs", "bounds")}
    else:
        common = {k: pipeline[k] for k in pipeline if k in
                  {"cell_size", "event_date_column", "feature_profile", "dataset_roles", "risk_grid_layer"}}
        prefixes = {"forecast_validation": ("forecast_",), "forecast_refresh": ("forecast_",),
                    "forecast": ("forecast_horizon", "forecast_history", "forecast_max_train", "forecast_gpkg", "forecast_csv", "forecast_report"),
                    "grid": (), "baseline": ("temporal_baseline",),
                    "supervised": ("supervised", "temporal_baseline_backtest"),
                    "monthly": ("monthly_supervised", "monthly_future", "wet_season", "auxiliary_event", "feature_sources", "feature_interactions"),
                    "monthly_evaluation": ("monthly_train", "monthly_test", "monthly_temporal"),
                    "ablation": ("monthly_train", "monthly_test", "ablation", "source_ablation")}[step]
        settings = {"pipeline": {**common, **{k: v for k, v in pipeline.items() if k.startswith(prefixes)}},
                    "roles": config.get("dataset_roles", {}), "boundary": config.get("boundary"),
                    "analysis_crs": config.get("analysis_crs")}
        if step == "monthly":
            settings["weather"] = config.get("weather")
    code_root = Path(__file__).parent
    if step == "forecast_validation":
        from urbanriskkit.forecast_validation import selected_forecast_path
        source_ids.append(identity(selected_forecast_path(config, options)))
    code = hashlib.sha256()
    for path in sorted(code_root.rglob("*.py")):
        if "dashboard" not in path.parts and path.name != "status.py":
            code.update(str(path.relative_to(code_root)).encode())
            code.update(path.read_bytes())
    dependencies = {}
    for dep in DEPENDENCIES[step]:
        dependencies[dep] = {"config": provenance(config, dep)["fingerprint"],
                             "manifest": identity(manifest_path(config, dep))}
    payload = _clean({"settings": settings, "sources": source_ids, "dependencies": dependencies,
                      "options": options or {}, "code_version": code.hexdigest()})
    payload["fingerprint"] = hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()
    return payload


def output_paths(config, step):
    paths = effective_artifact_paths(config)
    if step == "download":
        root = Path(config.get("_project_root", Path.cwd()))
        sources = [config.get("boundary", {}), *config.get("datasets", {}).values(),
                   config.get("weather", {}).get("daily_summaries", {})]
        return [root / item["local_path"] for item in sources if item.get("local_path")]
    if step == "ablation":
        summaries = [Path(paths["ablation_output_dir"]) / f"monthly_ablation_{kind}_metrics.csv"
                     for kind in ("classification", "regression")]
        outputs = summaries + [metrics_by_cutoff_path(path) for path in summaries]
        outputs.append(Path(paths["ablation_output_dir"]) / "source_ablation_plan.json")
        return outputs
    outputs = [Path(paths[key]) for key in OUTPUT_KEYS[step]]
    root = Path(config.get("_project_root", Path.cwd())) / "outputs" / "reports" / config.get("city", "city")
    if step == "monthly":
        from urbanriskkit.temporal import temporal_report_path
        outputs.append(temporal_report_path(config))
        from urbanriskkit.experimental.source_features import registry_path
        outputs.append(registry_path(config))
    elif step == "monthly_evaluation":
        outputs.extend(metrics_by_cutoff_path(paths[f"monthly_temporal_holdout_{kind}_metrics_csv"])
                       for kind in ("classification", "regression"))
        outputs.append(Path(paths["monthly_temporal_holdout_classification_metrics_csv"]).with_name("monthly_prioritization_benchmarks.csv"))
    elif step == "intermediate":
        outputs.extend(root / "preparation" / f"{name}.json" for name in config.get("datasets", {}))
    elif step == "baseline":
        outputs.append(Path(paths["temporal_baseline_csv"]).with_suffix(".coverage.json"))
    return outputs


def manifest_valid(config, step, options=None):
    try:
        data = json.loads(manifest_path(config, step).read_text(encoding="utf-8"))
        return (data["status"] == "complete" and
                data["provenance"]["fingerprint"] == provenance(config, step, options if options is not None else data["provenance"].get("options"))["fingerprint"] and
                {str(path.resolve()) for path in output_paths(config, step)}.issubset({item["path"] for item in data["artifacts"]}) and
                data["artifacts"] == [identity(item["path"]) for item in data["artifacts"]] and
                all(path.is_file() for path in output_paths(config, step)))
    except (OSError, ValueError, KeyError, TypeError):
        return False


def apply_manifest_status(config, stages):
    result = []
    invalid = set()
    for stage in stages:
        if stage.key in {"download", "forecast_refresh"}:
            result.append(stage)
            continue
        inherited = any(dep in invalid for dep in DEPENDENCIES[stage.key])
        if inherited or not manifest_valid(config, stage.key):
            invalid.add(stage.key)
            if stage.state in {"ready", "partial"}:
                stage = replace(stage, state="stale", detail="Stale: provenance missing, interrupted, or inputs/configuration changed. Rebuild required.")
        result.append(stage)
    return result
