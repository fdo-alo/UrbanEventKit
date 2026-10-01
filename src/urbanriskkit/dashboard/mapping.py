from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

import geopandas as gpd
import pandas as pd
import yaml

from urbanriskkit.cleaning import normalize_dataset
from urbanriskkit.io import resolve_local_path
from urbanriskkit.schemas import load_schema
from urbanriskkit.validation import validate_dataset


SUGGESTION_ALIASES = {
    "event_id": ("eventid", "incidentid", "reportid", "folio", "idreporte", "servicerequestid"),
    "event_date": ("eventdate", "incidentdate", "reportdate", "fecha", "fechareporte", "requesteddatetime"),
    "event_type": ("eventtype", "incidenttype", "reporttype", "categoria", "category", "reporte", "tipodefalla", "servicename"),
    "event_subtype": ("eventsubtype", "subcategory", "subtype", "clasificacion", "servicesubtype"),
    "event_magnitude": ("eventmagnitude", "magnitude", "intensity", "intensidad", "severity", "severidad", "amount", "valor"),
    "asset_id": ("assetid", "infrastructureid", "facilityid", "nodeid", "idactivo"),
    "asset_type": ("assettype", "infrastructuretype", "facilitytype", "tipoactivo", "tipo"),
    "area_id": ("areaid", "zoneid", "districtid", "cvecol"),
}
LONGITUDE_ALIASES = ("longitude", "longitud", "lon", "lng", "x", "xcoord")
LATITUDE_ALIASES = ("latitude", "latitud", "lat", "y", "ycoord")
HIDDEN_CANONICAL_COLUMNS = {"geometry", "source_city", "source_dataset"}


def inspect_dataset_source(
    dataset_config: dict[str, Any],
    *,
    sample_size: int = 50,
) -> dict[str, Any]:
    """Read a bounded source sample for the interactive mapping UI."""
    path = resolve_local_path(dataset_config)
    if not path.exists():
        raise FileNotFoundError(f"Dataset file does not exist: {path}")

    file_format = dataset_config["format"]
    frame = read_source_sample(dataset_config, sample_size=sample_size)

    columns = [str(column) for column in frame.columns]
    current_map = dataset_config.get("column_map", {})
    suggestions = suggest_column_map(columns, dataset_config["schema"])
    suggestions.update(
        (source, target)
        for source, target in current_map.items()
        if source in columns
    )
    geometry = deepcopy(dataset_config.get("geometry", {}))
    if file_format == "csv" and dataset_config.get("mapping_status") == "pending":
        geometry["type"] = "coordinate_columns"
    if geometry.get("type") == "coordinate_columns":
        geometry.setdefault(
            "longitude_column",
            suggest_coordinate_column(columns, LONGITUDE_ALIASES),
        )
        geometry.setdefault(
            "latitude_column",
            suggest_coordinate_column(columns, LATITUDE_ALIASES),
        )

    return {
        "path": str(path),
        "format": file_format,
        "row_sample_size": len(frame),
        "columns": [
            {
                "name": column,
                "dtype": str(frame[column].dtype),
                "example": _display_value(frame[column].dropna().iloc[0])
                if frame[column].notna().any()
                else None,
                "mapped_to": suggestions.get(column),
            }
            for column in columns
        ],
        "sample": dataframe_records(frame.head(8)),
        "geometry": geometry,
    }


def schema_mapping_options(schema_name: str) -> list[dict[str, Any]]:
    schema = load_schema(schema_name)
    return [
        {
            "name": name,
            "dtype": rules.get("dtype"),
            "required": rules.get("required", True),
            "nullable": rules.get("nullable", True),
        }
        for name, rules in schema.get("columns", {}).items()
        if name not in HIDDEN_CANONICAL_COLUMNS
    ]


def suggest_column_map(columns: list[str], schema_name: str) -> dict[str, str]:
    available_targets = {option["name"] for option in schema_mapping_options(schema_name)}
    suggestions: dict[str, str] = {}
    used: set[str] = set()
    for column in columns:
        normalized = _normalized_name(column)
        target = None
        if column in available_targets:
            target = column
        else:
            for canonical, aliases in SUGGESTION_ALIASES.items():
                if canonical in available_targets and normalized in aliases:
                    target = canonical
                    break
        if target and target not in used:
            suggestions[column] = target
            used.add(target)
    return suggestions


def build_adapter_config(
    original_config: dict[str, Any],
    payload: dict[str, Any],
    source_columns: list[str],
) -> dict[str, Any]:
    """Build and validate a dataset adapter from a browser payload."""
    adapter = deepcopy(original_config)
    adapter.pop("mapping_status", None)
    schema_name = original_config["schema"]
    allowed_targets = {option["name"] for option in schema_mapping_options(schema_name)}
    allowed_targets.update(original_config.get("column_map", {}).values())
    raw_map = payload.get("column_map", {})
    if not isinstance(raw_map, dict):
        raise ValueError("column_map must be an object.")
    column_map = {
        str(source): str(target)
        for source, target in raw_map.items()
        if target not in {None, ""}
    }
    unknown_sources = sorted(set(column_map) - set(source_columns))
    unknown_targets = sorted(set(column_map.values()) - allowed_targets)
    if unknown_sources:
        raise ValueError(f"Mapping references unknown source columns: {unknown_sources}")
    if unknown_targets:
        raise ValueError(f"Mapping references unknown canonical columns: {unknown_targets}")
    if len(column_map.values()) != len(set(column_map.values())):
        raise ValueError("Each canonical column can be mapped only once.")
    adapter["column_map"] = column_map

    geometry = payload.get("geometry")
    if not isinstance(geometry, dict):
        raise ValueError("geometry must be an object.")
    strategy = geometry.get("type")
    if strategy == "coordinate_columns":
        longitude = str(geometry.get("longitude_column", ""))
        latitude = str(geometry.get("latitude_column", ""))
        if longitude not in source_columns or latitude not in source_columns:
            raise ValueError("Select valid longitude and latitude source columns.")
        adapter["geometry"] = {
            "type": strategy,
            "longitude_column": longitude,
            "latitude_column": latitude,
            "crs": str(geometry.get("crs") or "EPSG:4326"),
        }
    elif strategy == "existing_geometry":
        adapter["geometry"] = {
            "type": strategy,
            "crs": str(geometry.get("crs") or "EPSG:4326"),
        }
    else:
        raise ValueError("Geometry type must be existing_geometry or coordinate_columns.")

    date_columns = [
        target
        for target in column_map.values()
        if target == "event_date" or target.endswith("_date")
    ]
    if date_columns:
        adapter["date_columns"] = sorted(set(date_columns))
    else:
        adapter.pop("date_columns", None)

    unit = str(payload.get("magnitude_unit", "")).strip()
    constants = dict(adapter.get("constant_columns", {}))
    if unit:
        constants["event_magnitude_unit"] = unit
    else:
        constants.pop("event_magnitude_unit", None)
    if constants:
        adapter["constant_columns"] = constants
    else:
        adapter.pop("constant_columns", None)

    normalization = payload.get("magnitude_normalization") or {"method": "none"}
    normalizations = dict(adapter.get("numeric_normalizations", {}))
    method = normalization.get("method", "none")
    if "event_magnitude" in column_map.values() and method != "none":
        settings: dict[str, Any] = {
            "method": method,
            "output_column": "event_magnitude_normalized",
        }
        if method == "fixed_range":
            settings["minimum"] = float(normalization["minimum"])
            settings["maximum"] = float(normalization["maximum"])
            if settings["maximum"] <= settings["minimum"]:
                raise ValueError("Magnitude maximum must be greater than minimum.")
        elif method != "min_max":
            raise ValueError("Unsupported magnitude normalization method.")
        normalizations["event_magnitude"] = settings
    else:
        normalizations.pop("event_magnitude", None)
    if normalizations:
        adapter["numeric_normalizations"] = normalizations
    else:
        adapter.pop("numeric_normalizations", None)
    return adapter


def preview_adapter(
    dataset_config: dict[str, Any],
    payload: dict[str, Any],
    *,
    sample_size: int = 500,
) -> dict[str, Any]:
    inspection = inspect_dataset_source(dataset_config, sample_size=sample_size)
    source_columns = [column["name"] for column in inspection["columns"]]
    adapter = build_adapter_config(dataset_config, payload, source_columns)

    source = read_source_sample(dataset_config, sample_size=sample_size)
    normalized = normalize_dataset(source, adapter)
    validate_dataset(normalized, adapter["schema"])
    public_adapter = {
        key: value for key, value in adapter.items() if not key.startswith("_")
    }
    return {
        "ok": True,
        "source_rows_checked": len(source),
        "normalized_rows": len(normalized),
        "normalized_columns": [str(column) for column in normalized.columns],
        "sample": dataframe_records(normalized.head(8)),
        "adapter": public_adapter,
        "yaml": yaml.safe_dump(public_adapter, sort_keys=False, allow_unicode=True),
    }


def read_source_sample(
    dataset_config: dict[str, Any],
    *,
    sample_size: int,
) -> pd.DataFrame | gpd.GeoDataFrame:
    """Read early records without scanning an entire multi-gigabyte GeoJSON."""
    path = resolve_local_path(dataset_config)
    file_format = dataset_config["format"]
    if file_format == "csv":
        return pd.read_csv(path, nrows=sample_size)
    if file_format == "geojson":
        features = _stream_geojson_features(path, sample_size)
        return gpd.GeoDataFrame.from_features(
            features,
            crs=dataset_config.get("geometry", {}).get("crs"),
        )
    if file_format == "gpkg":
        return gpd.read_file(
            path,
            layer=dataset_config.get("layer"),
            rows=sample_size,
        )
    raise ValueError(f"Unsupported dataset format: {file_format}")


def _stream_geojson_features(path: Path, limit: int) -> list[dict[str, Any]]:
    decoder = json.JSONDecoder()
    features: list[dict[str, Any]] = []
    buffer = ""
    position = 0
    features_started = False

    with path.open("r", encoding="utf-8-sig") as source:
        while len(features) < limit:
            if position >= len(buffer) - 1:
                chunk = source.read(1024 * 1024)
                if not chunk:
                    break
                buffer = buffer[position:] + chunk
                position = 0

            if not features_started:
                marker = buffer.find('"features"', position)
                if marker < 0:
                    chunk = source.read(1024 * 1024)
                    if not chunk:
                        break
                    buffer = buffer[-32:] + chunk
                    position = 0
                    continue
                array_start = buffer.find("[", marker)
                if array_start < 0:
                    position = marker
                    continue
                position = array_start + 1
                features_started = True

            while position < len(buffer) and buffer[position] in " \r\n\t,":
                position += 1
            if position < len(buffer) and buffer[position] == "]":
                break
            try:
                feature, end = decoder.raw_decode(buffer, position)
            except json.JSONDecodeError:
                chunk = source.read(1024 * 1024)
                if not chunk:
                    raise ValueError(f"Could not parse GeoJSON feature sample: {path}")
                buffer += chunk
                continue
            if isinstance(feature, dict):
                features.append(feature)
            position = end

    if not features:
        raise ValueError(f"GeoJSON contains no readable features: {path}")
    return features


def dataframe_records(frame: pd.DataFrame) -> list[dict[str, Any]]:
    display = frame.copy()
    if isinstance(display, gpd.GeoDataFrame) and display.geometry.name in display.columns:
        geometry_name = display.geometry.name
        geometry_values = display.geometry.map(
            lambda geometry: geometry.wkt if geometry is not None else None
        )
        display = pd.DataFrame(display.drop(columns=[geometry_name]))
        display[geometry_name] = geometry_values
    return [
        {str(key): _json_value(value) for key, value in record.items()}
        for record in display.to_dict(orient="records")
    ]


def suggest_coordinate_column(columns: list[str], aliases: tuple[str, ...]) -> str | None:
    for column in columns:
        if _normalized_name(column) in aliases:
            return column
    return None


def _normalized_name(value: str) -> str:
    return re_sub_non_alphanumeric(str(value).lower())


def re_sub_non_alphanumeric(value: str) -> str:
    return "".join(character for character in value if character.isalnum())


def _display_value(value: Any) -> str:
    value = _json_value(value)
    text = str(value)
    return text if len(text) <= 90 else text[:87] + "..."


def _json_value(value: Any) -> Any:
    if value is None or value is pd.NA:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(value, (pd.Timestamp, Path)):
        return str(value)
    if hasattr(value, "item"):
        try:
            return value.item()
        except (TypeError, ValueError):
            pass
    if isinstance(value, (str, int, float, bool)):
        return value
    return str(value)
