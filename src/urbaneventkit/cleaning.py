from __future__ import annotations

import geopandas as gpd
import pandas as pd
from shapely.geometry import Point

from urbaneventkit.schemas import load_schema
from urbaneventkit.duplicates import row_duplicate_mask, drop_duplicate_rows


def apply_row_filters(
    df: pd.DataFrame | gpd.GeoDataFrame,
    row_filters: list[dict] | None,
) -> pd.DataFrame | gpd.GeoDataFrame:
    """Keep rows matching configured source-column values."""
    if not row_filters:
        return df

    result = df.copy()
    for row_filter in row_filters:
        column = row_filter["column"]
        if column not in result.columns:
            raise ValueError(f"Row filter references missing column: {column}. "
                             "row_filters run BEFORE column_map; use the original source column name.")

        if "equals" in row_filter:
            result = result.loc[result[column] == row_filter["equals"]]
        elif "in" in row_filter:
            result = result.loc[result[column].isin(row_filter["in"])]
        else:
            raise ValueError(
                f"Row filter for '{column}' requires 'equals' or 'in'."
            )

    return result.copy()


def apply_row_cleanup(
    df: pd.DataFrame | gpd.GeoDataFrame,
    *,
    drop_missing: list[str] | None = None,
    drop_duplicates: list[str] | None = None,
) -> pd.DataFrame | gpd.GeoDataFrame:
    """Remove unusable or duplicate rows using canonical column names."""
    result = df.copy()
    for columns, label in (
        (drop_missing, "drop_missing"),
        (drop_duplicates, "drop_duplicates"),
    ):
        if not columns:
            continue
        missing = [column for column in columns if column not in result.columns]
        if missing:
            raise ValueError(f"{label} references missing columns: {missing}")

    if drop_missing:
        result = result.dropna(subset=drop_missing)
    if drop_duplicates:
        result = drop_duplicate_rows(result, subset=drop_duplicates)
    return result.copy()


def apply_column_map(
    df: pd.DataFrame | gpd.GeoDataFrame,
    column_map: dict[str, str] | None,
    strict: bool = True,
) -> pd.DataFrame | gpd.GeoDataFrame:
    """
    Rename source columns to UrbanEventKit schema columns.
    """
    if not column_map:
        return df

    missing_source_columns = [
        source for source in column_map.keys()
        if source not in df.columns
    ]

    if strict and missing_source_columns:
        raise ValueError(
            "Column map contains source columns that are not present in the dataset: "
            f"{missing_source_columns}"
        )

    existing_map = {
        source: target
        for source, target in column_map.items()
        if source in df.columns
    }

    return df.rename(columns=existing_map)


def add_source_metadata(
    df: pd.DataFrame | gpd.GeoDataFrame,
    source_city: str,
    source_dataset: str,
) -> pd.DataFrame | gpd.GeoDataFrame:
    """
    Add source metadata required by UrbanEventKit schemas.
    """
    df = df.copy()
    df["source_city"] = source_city
    df["source_dataset"] = source_dataset
    return df


def normalize_dates(
    df: pd.DataFrame | gpd.GeoDataFrame,
    date_columns: list[str],
    date_formats: dict[str, str] | None = None,
    rollover_masks: dict | None = None,
) -> pd.DataFrame | gpd.GeoDataFrame:
    """Parse dates, accepting exact 24:00 as next-day 00:00.

    24:01 and nonzero seconds/fractions remain invalid; source values are
    never overwritten. Explicit date_formats retain control of date order.
    """
    df = df.copy()
    pattern = r"(?P<day>.+[T\s])24:00(?P<seconds>:00(?:[.,]0+)?)?(?P<zone>Z|[+-]\d{2}:?\d{2})?$"
    for column in date_columns:
        if column not in df.columns:
            continue
        text = df[column].astype("string").str.strip()
        rollover = text.str.fullmatch(pattern, na=False)
        if rollover.any():
            corrected = df[column].astype(object).copy()
            corrected.loc[rollover] = text.loc[rollover].str.replace(
                pattern, r"\g<day>00:00\g<seconds>\g<zone>", regex=True,
            )
        else:
            corrected = df[column]
        parsed = pd.to_datetime(corrected, errors="coerce", format=(date_formats or {}).get(column))
        if rollover.any():
            rollover_dates = pd.to_datetime(corrected.loc[rollover], errors="coerce",
                                            format=(date_formats or {}).get(column))
            parsed.loc[rollover] = rollover_dates + pd.DateOffset(days=1)
        df[column] = parsed
        if rollover_masks is not None:
            rollover_masks[column] = rollover & parsed.notna()
    return df


def deduplicate_midnight_aliases(frame, rollover, report):
    """Remove only identical event records linked by a proven 24:00 alias."""
    report["removed_equivalent_midnight_rows"] = 0
    report["midnight_identity_conflict_groups"] = 0
    if "event_id" not in frame or "event_date" not in frame or not rollover.any():
        return frame
    identified = frame.event_id.notna() & frame.event_id.astype("string").str.strip().ne("").fillna(False)
    candidates = frame.loc[identified & row_duplicate_mask(frame, ["event_id", "event_date"], keep=False)]
    removed = []
    for _, group in candidates.groupby(["event_id", "event_date"], sort=False):
        rolled = rollover.reindex(group.index, fill_value=False)
        if not rolled.any() or rolled.all():
            continue
        if len(drop_duplicate_rows(group)) != 1:
            report["midnight_identity_conflict_groups"] += 1
            continue
        # Prefer the original canonical 00:00 record; all row values agree.
        keep = group.index[~rolled][0]
        removed.extend(index for index in group.index if index != keep)
    report["removed_equivalent_midnight_rows"] = len(removed)
    return frame.drop(index=removed).copy()


def apply_value_map(
    df: pd.DataFrame | gpd.GeoDataFrame,
    value_map: dict[str, dict] | None,
) -> pd.DataFrame | gpd.GeoDataFrame:
    """Map source category values after columns have canonical names."""
    if not value_map:
        return df

    df = df.copy()

    for column, mapping in value_map.items():
        if column not in df.columns:
            raise ValueError(f"Value map references missing column: {column}")
        df[column] = df[column].replace(mapping)

    return df


def add_constant_columns(
    df: pd.DataFrame | gpd.GeoDataFrame,
    constants: dict[str, object] | None,
) -> pd.DataFrame | gpd.GeoDataFrame:
    """Add canonical metadata values declared by a dataset adapter."""
    if not constants:
        return df
    result = df.copy()
    for column, value in constants.items():
        result[column] = value
    return result


def apply_numeric_normalizations(
    df: pd.DataFrame | gpd.GeoDataFrame,
    normalizations: dict[str, dict] | None,
) -> pd.DataFrame | gpd.GeoDataFrame:
    """Create reproducible normalized numeric columns from canonical values."""
    if not normalizations:
        return df
    result = df.copy()
    for source_column, settings in normalizations.items():
        if source_column not in result.columns:
            raise ValueError(
                f"Numeric normalization references missing column: {source_column}"
            )
        method = settings.get("method", "min_max")
        output_column = settings.get(
            "output_column", f"{source_column}_normalized"
        )
        values = pd.to_numeric(result[source_column], errors="coerce")
        if method == "min_max":
            minimum = values.min()
            maximum = values.max()
        elif method == "fixed_range":
            minimum = float(settings["minimum"])
            maximum = float(settings["maximum"])
        else:
            raise ValueError(f"Unsupported numeric normalization method: {method}")
        if pd.isna(minimum) or pd.isna(maximum) or maximum <= minimum:
            result[output_column] = 0.0
        else:
            result[output_column] = ((values - minimum) / (maximum - minimum)).clip(0, 1)
    return result


def build_geometry(
    df: pd.DataFrame | gpd.GeoDataFrame,
    geometry_config: dict,
) -> gpd.GeoDataFrame:
    """Create or select geometry using the configured strategy."""
    strategy = geometry_config.get("type", "existing_geometry")
    crs = geometry_config.get("crs")

    if strategy == "existing_geometry":
        if not isinstance(df, gpd.GeoDataFrame) or "geometry" not in df.columns:
            raise ValueError(
                "Geometry strategy 'existing_geometry' requires a geospatial dataset."
            )
        result = df.copy()
        if result.crs is None and crs is not None:
            result = result.set_crs(crs)
        return result

    if strategy == "coordinate_columns":
        longitude_column = geometry_config["longitude_column"]
        latitude_column = geometry_config["latitude_column"]
        missing = [
            column
            for column in (longitude_column, latitude_column)
            if column not in df.columns
        ]
        if missing:
            raise ValueError(f"Geometry coordinate columns are missing: {missing}")

        longitude = pd.to_numeric(df[longitude_column], errors="coerce")
        latitude = pd.to_numeric(df[latitude_column], errors="coerce")
        geometries = [
            Point(x, y) if pd.notna(x) and pd.notna(y) else None
            for x, y in zip(longitude, latitude)
        ]
        return gpd.GeoDataFrame(df.copy(), geometry=geometries, crs=crs)

    raise ValueError(f"Unsupported geometry strategy: {strategy}")


def coerce_schema_types(
    df: pd.DataFrame | gpd.GeoDataFrame,
    schema_name: str,
) -> pd.DataFrame | gpd.GeoDataFrame:
    """Coerce configured canonical columns according to their data schema."""
    df = df.copy()
    columns = load_schema(schema_name).get("columns", {})

    for column, rules in columns.items():
        if column not in df.columns or not rules.get("coerce", False):
            continue

        dtype = rules.get("dtype")
        if dtype == "string":
            df[column] = df[column].astype("string")
        elif dtype == "datetime":
            df[column] = pd.to_datetime(df[column], errors="coerce")
        elif dtype in {"integer", "number"}:
            df[column] = pd.to_numeric(df[column], errors="coerce")

    return df


def normalize_dataset(
    gdf: pd.DataFrame | gpd.GeoDataFrame,
    dataset_config: dict,
    report: dict | None = None,
) -> gpd.GeoDataFrame:
    """
    Normalize a loaded dataset to the UrbanEventKit internal schema.
    """
    gdf = gdf.copy().reset_index(drop=True)
    report = report if report is not None else {}
    report.update(original_rows=gdf.attrs.get("read_original_rows", len(gdf)), original_crs=str(getattr(gdf, "crs", None) or
                  dataset_config.get("geometry", {}).get("crs")),
                  filters=dataset_config.get("row_filters", []),
                  transformations={k: v for k, v in dataset_config.items() if k in
                    {"column_map", "value_map", "drop_missing", "drop_duplicates", "drop_exact_duplicates", "constant_columns",
                     "date_columns", "date_formats", "numeric_normalizations", "geometry"}})

    gdf = apply_row_filters(gdf, dataset_config.get("row_filters"))

    report["after_row_filters"] = len(gdf)

    gdf = apply_column_map(
        gdf,
        dataset_config.get("column_map"),
    )

    report["exact_duplicate_rows"] = int(row_duplicate_mask(gdf).sum())
    id_column = {"events": "event_id", "auxiliary_events": "event_id", "asset_points": "asset_id"}.get(dataset_config["schema"])
    distinct = drop_duplicate_rows(gdf)
    report["repeated_identifiers_distinct_rows"] = int(distinct[id_column].duplicated().sum()) if id_column in distinct else 0
    report["duplicate_note"] = "Repeated IDs with different row values are candidates for valid repeats; source semantics required."
    before_cleanup = len(gdf)
    if not isinstance(dataset_config.get("drop_exact_duplicates", False), bool):
        raise ValueError("drop_exact_duplicates must be true or false.")
    if dataset_config.get("drop_exact_duplicates", False):
        gdf = drop_duplicate_rows(gdf).copy()
    report["removed_exact_duplicates"] = before_cleanup - len(gdf)
    gdf = apply_row_cleanup(
        gdf,
        drop_missing=dataset_config.get("drop_missing"),
        drop_duplicates=dataset_config.get("drop_duplicates"),
    )

    report["removed_configured_cleanup"] = before_cleanup - len(gdf)
    gdf = apply_value_map(gdf, dataset_config.get("value_map"))

    gdf = add_constant_columns(gdf, dataset_config.get("constant_columns"))

    gdf = add_source_metadata(
        gdf,
        source_city=dataset_config["source_city"],
        source_dataset=dataset_config["source_dataset"],
    )

    date_columns = dataset_config.get("date_columns", [])
    rollover_masks = {}
    gdf = normalize_dates(gdf, date_columns, dataset_config.get("date_formats"), rollover_masks)
    # Non-nullable dates cannot participate in historical/future windows.
    from urbaneventkit.schemas import load_schema
    required_dates = [name for name, rules in load_schema(dataset_config["schema"]).get("columns", {}).items()
                      if rules.get("dtype") == "datetime" and not rules.get("nullable", True) and name in gdf]
    for column in required_dates:
        if column not in date_columns:
            gdf = normalize_dates(gdf, [column], dataset_config.get("date_formats"), rollover_masks)
    invalid_dates = gdf[required_dates].isna().any(axis=1)
    report["rejected_invalid_dates"] = int(invalid_dates.sum())
    gdf = gdf.loc[~invalid_dates].copy()

    report["normalized_24_hour_dates"] = {column: int(mask.sum()) for column, mask in rollover_masks.items()}
    gdf = build_geometry(gdf, dataset_config["geometry"])
    gdf = coerce_schema_types(gdf, dataset_config["schema"])
    rollover = rollover_masks.get("event_date", pd.Series(False, index=gdf.index))
    gdf = deduplicate_midnight_aliases(gdf, rollover, report)
    distinct_final = drop_duplicate_rows(gdf)
    report["remaining_repeated_identifiers_distinct_rows"] = int(distinct_final[id_column].duplicated().sum()) if id_column in distinct_final else 0
    if "event_date" in gdf:
        from urbaneventkit.temporal import audit_event_timestamps
        report["timestamp_audit"] = audit_event_timestamps(gdf)
    gdf = apply_numeric_normalizations(
        gdf,
        dataset_config.get("numeric_normalizations"),
    )

    return gdf
