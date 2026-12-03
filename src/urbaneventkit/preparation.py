"""Structured preparation accounting, without mutating source files."""
from datetime import datetime, timezone
import uuid
from pathlib import Path

from urbaneventkit.cleaning import normalize_dataset
from urbaneventkit.geo_cleaning import ensure_crs, remove_invalid_geometries, filter_by_bounds
from urbaneventkit.io import load_dataset
from urbaneventkit.manifests import atomic_json
from urbaneventkit.validation import validate_dataset


def prepare_dataset(config, name, dataset):
    report = {"dataset": name, "status": "running", "warnings": [],
              "run_id": uuid.uuid4().hex, "created_at": datetime.now(timezone.utc).isoformat()}
    root = Path(config.get("_project_root", Path.cwd())) / "outputs" / "reports" / config.get("city", "city") / "preparation"
    try:
        frame = normalize_dataset(load_dataset(dataset), dataset, report=report)
        frame = ensure_crs(frame, dataset["geometry"].get("crs", config["default_crs"]))
        before = len(frame)
        frame = remove_invalid_geometries(frame)
        # Geographic point coordinates must be finite and on Earth.
        if frame.crs.is_geographic and not frame.empty and frame.geom_type.eq("Point").all():
            frame = frame.loc[frame.geometry.x.between(-180, 180) & frame.geometry.y.between(-90, 90)].copy()
        report["rejected_invalid_geometry"] = before - len(frame)
        before = len(frame)
        if config.get("bounds"):
            frame = filter_by_bounds(frame, config["bounds"], config["bounds"].get("crs", config["default_crs"]))
        report["outside_geographic_bounds"] = before - len(frame)
        frame = frame.to_crs(config["analysis_crs"])
        before = len(frame)
        frame = remove_invalid_geometries(frame)
        report["rejected_invalid_geometry"] += before - len(frame)
        report.update(final_rows=len(frame), analysis_crs=str(frame.crs))
        if "event_date" in frame:
            from urbaneventkit.temporal import temporal_coverage
            if not frame.empty:
                report["temporal_coverage"] = temporal_coverage(frame.event_date)
                if report["temporal_coverage"]["suspect_periods"]:
                    report["warnings"].append("Temporal coverage contains suspect months; review before backtesting.")
            report["effective_date_range"] = {"start": str(frame.event_date.min()), "end": str(frame.event_date.max())}
        if report["original_rows"] and len(frame) / report["original_rows"] < 0.5:
            report["warnings"].append("More than 50% of original records were removed; review filters and cleaning.")
        if report.get("midnight_identity_conflict_groups", 0):
            report["warnings"].append("24:00/00:00 records share event ID and instant but have different attributes; conflicting records were retained.")
        if report.get("timestamp_audit", {}).get("exact_duplicate_rows", 0):
            report["warnings"].append("Identical rows remain; set drop_exact_duplicates: true only if source semantics identify these as duplicate records.")
        if report.get("remaining_repeated_identifiers_distinct_rows", report["repeated_identifiers_distinct_rows"]):
            report["warnings"].append("Repeated identifiers have distinct records; review source semantics before deduplication.")
        validate_dataset(frame, dataset["schema"])
        report["status"] = "complete"
        return frame
    except Exception as exc:
        report.update(status="error", error=str(exc))
        raise
    finally:
        atomic_json(root / name / f"{report['run_id']}.json", report)
        atomic_json(root / f"{name}.json", report)
