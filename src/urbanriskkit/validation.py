from __future__ import annotations

import geopandas as gpd
import pandas as pd
from pandas.api import types as pandas_types
from pyproj import CRS

from urbanriskkit.schemas import get_required_columns, load_schema


DATASET_SCHEMA_NAMES = (
    "asset_points",
    "risk_events",
    "auxiliary_events",
    "area_covariates",
    "boundary",
)

# Public compatibility alias for callers that inspect required columns.
REQUIRED_COLUMNS = {
    schema_name: get_required_columns(schema_name)
    for schema_name in DATASET_SCHEMA_NAMES
}

EXPECTED_ROLE_SCHEMAS = {
    "events": "risk_events",
    "assets": "asset_points",
    "auxiliary_events": "auxiliary_events",
}


def validate_required_columns(
    df: pd.DataFrame | gpd.GeoDataFrame,
    schema_name: str,
) -> None:
    """Validate required columns for an UrbanRiskKit data contract."""
    required = get_required_columns(schema_name)
    missing = [column for column in required if column not in df.columns]

    if missing:
        raise ValueError(
            f"Dataset does not match schema '{schema_name}'. "
            f"Missing columns: {missing}"
        )


def validate_geometry(gdf: gpd.GeoDataFrame) -> None:
    """Validate that geometry and CRS are present and non-empty."""
    if not isinstance(gdf, gpd.GeoDataFrame):
        raise TypeError("Expected a GeoDataFrame.")

    if gdf.geometry.name not in gdf.columns:
        raise ValueError("GeoDataFrame does not have a valid geometry column.")

    if gdf.crs is None:
        raise ValueError("GeoDataFrame is missing CRS information.")

    empty_count = int(gdf.geometry.is_empty.sum())
    null_count = int(gdf.geometry.isna().sum())
    if empty_count > 0 or null_count > 0:
        raise ValueError(
            f"Invalid geometries found. Empty: {empty_count}, Null: {null_count}"
        )


def validate_column_types(
    df: pd.DataFrame | gpd.GeoDataFrame,
    schema_name: str,
) -> None:
    """Validate canonical column dtypes, nullability, and uniqueness."""
    schema = load_schema(schema_name)
    errors: list[str] = []

    for column, rules in schema.get("columns", {}).items():
        if column not in df.columns:
            continue

        series = df[column]
        if not rules.get("nullable", True) and series.isna().any():
            errors.append(f"'{column}' contains {int(series.isna().sum())} null values")

        if rules.get("unique", False) and series.duplicated().any():
            errors.append(
                f"'{column}' contains {int(series.duplicated().sum())} duplicate values"
            )

        numeric = pd.to_numeric(series, errors="coerce")
        if rules.get("minimum") is not None and (numeric.dropna() < rules["minimum"]).any():
            errors.append(f"'{column}' contains values below {rules['minimum']}")
        if rules.get("maximum") is not None and (numeric.dropna() > rules["maximum"]).any():
            errors.append(f"'{column}' contains values above {rules['maximum']}")

        expected = rules.get("dtype")
        valid = {
            "string": pandas_types.is_string_dtype(series.dtype),
            "datetime": pandas_types.is_datetime64_any_dtype(series.dtype),
            "integer": pandas_types.is_integer_dtype(series.dtype),
            "number": pandas_types.is_numeric_dtype(series.dtype),
            "boolean": pandas_types.is_bool_dtype(series.dtype),
            "geometry": (
                isinstance(df, gpd.GeoDataFrame)
                and column == df.geometry.name
            ),
        }.get(expected, False)

        if not valid:
            errors.append(
                f"'{column}' has dtype '{series.dtype}', expected '{expected}'"
            )

    if errors:
        raise ValueError(
            f"Dataset does not match schema '{schema_name}': " + "; ".join(errors)
        )


def validate_geometry_types(
    gdf: gpd.GeoDataFrame,
    schema_name: str,
) -> None:
    """Validate geometry families allowed by a data contract."""
    allowed_types = set(load_schema(schema_name).get("geometry_types", []))
    if not allowed_types:
        return

    actual_types = set(gdf.geometry.geom_type.dropna().unique())
    invalid_types = actual_types - allowed_types
    if invalid_types:
        raise ValueError(
            f"Schema '{schema_name}' allows geometry types {sorted(allowed_types)}, "
            f"but found {sorted(invalid_types)}."
        )


def validate_dataset(
    gdf: gpd.GeoDataFrame,
    schema_name: str,
) -> None:
    """Validate a normalized geospatial dataset against its contract."""
    validate_required_columns(gdf, schema_name)
    validate_geometry(gdf)
    validate_column_types(gdf, schema_name)
    validate_geometry_types(gdf, schema_name)


def _validate_geometry_config(
    geometry_config: dict,
    *,
    context: str,
    supported_strategies: set[str],
) -> None:
    strategy = geometry_config.get("type")
    if strategy not in supported_strategies:
        raise ValueError(
            f"{context}.geometry.type must be one of {sorted(supported_strategies)}. "
            f"Found: {strategy!r}"
        )

    if not geometry_config.get("crs"):
        raise ValueError(f"{context}.geometry.crs is required.")
    try:
        CRS.from_user_input(geometry_config["crs"])
    except Exception as exc:
        raise ValueError(f"{context}.geometry.crs is not a valid CRS.") from exc

    if strategy == "coordinate_columns":
        required = {"longitude_column", "latitude_column"}
        missing = sorted(required - geometry_config.keys())
        if missing:
            raise ValueError(
                f"{context}.geometry is missing coordinate settings: {missing}"
            )


def validate_config_structure(config: dict, *, allow_draft: bool = False) -> None:
    """Validate the common structure shared by every city YAML."""
    if config.get("status") == "draft" and not allow_draft:
        reason = config.get("draft_reason", "Configuration is still being verified.")
        raise ValueError(f"City config is marked as draft: {reason}")

    contract = load_schema("city_config")
    missing = [
        key for key in contract["required_top_level"] if key not in config
    ]
    if missing:
        raise ValueError(f"City config is missing required keys: {missing}")

    if not isinstance(config["datasets"], dict) or not config["datasets"]:
        raise ValueError("City config 'datasets' must be a non-empty mapping.")

    pipeline_config = config["pipeline"]
    if not isinstance(pipeline_config, dict):
        raise ValueError("City config 'pipeline' must be a mapping.")

    dataset_roles = pipeline_config.get("dataset_roles", {})
    required_roles = list(contract["required_pipeline_roles"])
    if pipeline_config.get("feature_profile") == "event_only":
        required_roles = [role for role in required_roles if role != "assets"]
    missing_roles = [
        role
        for role in required_roles
        if role not in dataset_roles
    ]
    if missing_roles:
        raise ValueError(
            "City config is missing required pipeline.dataset_roles: "
            f"{missing_roles}"
        )

    for key in ("default_crs", "analysis_crs"):
        try:
            crs = CRS.from_user_input(config[key])
        except Exception as exc:
            raise ValueError(f"City config '{key}' is not a valid CRS.") from exc
        if key == "analysis_crs" and not crs.is_projected:
            raise ValueError("City config 'analysis_crs' must be projected.")

    cell_size = pipeline_config.get("cell_size", 500)
    if not isinstance(cell_size, (int, float)) or cell_size <= 0:
        raise ValueError("pipeline.cell_size must be a positive number.")

    feature_profile = pipeline_config.get("feature_profile", "events_and_assets")
    if feature_profile not in {"event_only", "events_and_assets"}:
        raise ValueError(
            "pipeline.feature_profile must be event_only or events_and_assets."
        )

    enabled_workflows = pipeline_config.get("enabled_workflows")
    for key in ("forecast_horizon_months", "forecast_history_months", "forecast_max_train_cutoffs", "forecast_backtest_count"):
        if key in pipeline_config:
            from urbanriskkit.forecasting import positive_integer
            positive_integer(pipeline_config[key], key)
    supported_workflows = {
        "forecast_validation", "forecast_refresh",
        "forecast",
        "download",
        "intermediate",
        "grid",
        "baseline",
        "supervised",
        "monthly",
        "monthly_evaluation",
        "ablation",
    }
    if enabled_workflows is not None:
        if not isinstance(enabled_workflows, list):
            raise ValueError("pipeline.enabled_workflows must be a list.")
        unknown = sorted(set(enabled_workflows) - supported_workflows)
        if unknown:
            raise ValueError(
                f"pipeline.enabled_workflows contains unknown workflows: {unknown}."
            )

    backtest = pipeline_config.get("temporal_baseline_backtest")
    if backtest is not None:
        if not isinstance(backtest, dict):
            raise ValueError("pipeline.temporal_baseline_backtest must be a mapping.")
        horizons = backtest.get("horizons_months", [1, 3])
        if not isinstance(horizons, list) or not horizons:
            raise ValueError(
                "temporal backtest horizons_months must be a non-empty list."
            )
        try:
            normalized_horizons = [int(value) for value in horizons]
        except (TypeError, ValueError) as exc:
            raise ValueError(
                "temporal backtest horizons_months must contain integers."
            ) from exc
        if any(value <= 0 for value in normalized_horizons):
            raise ValueError(
                "temporal backtest horizons_months must contain positive integers."
            )
        primary_horizon = int(
            backtest.get("primary_horizon_months", min(normalized_horizons))
        )
        if primary_horizon not in normalized_horizons:
            raise ValueError(
                "primary_horizon_months must be included in horizons_months."
            )

    bounds = config.get("bounds")
    if bounds is not None:
        required_bounds = {"minx", "miny", "maxx", "maxy"}
        if not isinstance(bounds, dict) or not required_bounds.issubset(bounds):
            raise ValueError(
                "bounds must contain minx, miny, maxx, and maxy."
            )
        if bounds["minx"] >= bounds["maxx"] or bounds["miny"] >= bounds["maxy"]:
            raise ValueError("bounds minimum values must be below maximum values.")
        try:
            CRS.from_user_input(bounds.get("crs", config["default_crs"]))
        except Exception as exc:
            raise ValueError("bounds.crs is not a valid CRS.") from exc

    supported_formats = set(contract["supported_formats"])
    supported_strategies = set(contract["supported_geometry_strategies"])
    configured_items = [("boundary", config["boundary"])] + [
        (f"datasets.{name}", dataset_config)
        for name, dataset_config in config["datasets"].items()
    ]

    for context, dataset_config in configured_items:
        if not isinstance(dataset_config, dict):
            raise ValueError(f"{context} must be a mapping.")
        if dataset_config.get("mapping_status") == "pending":
            raise ValueError(
                f"{context} requires column mapping before workflows can run."
            )
        required_key = (
            "required_boundary_keys"
            if context == "boundary"
            else "required_dataset_keys"
        )
        missing = [
            key for key in contract[required_key] if key not in dataset_config
        ]
        if missing:
            raise ValueError(f"{context} is missing required keys: {missing}")

        if dataset_config["format"] not in supported_formats:
            raise ValueError(
                f"{context}.format must be one of {sorted(supported_formats)}."
            )

        load_schema(dataset_config["schema"])
        geometry_config = dataset_config["geometry"]
        if not isinstance(geometry_config, dict):
            raise ValueError(f"{context}.geometry must be a mapping.")

        _validate_geometry_config(
            geometry_config,
            context=context,
            supported_strategies=supported_strategies,
        )


def validate_dataset_roles(config: dict) -> None:
    """Validate that pipeline roles point to compatible data contracts."""
    from urbanriskkit.pipeline_config import get_dataset_names

    for role, expected_schema in EXPECTED_ROLE_SCHEMAS.items():
        assets_optional = (
            role == "assets"
            and config.get("pipeline", {}).get("feature_profile") == "event_only"
        )
        dataset_names = get_dataset_names(
            config,
            role,
            required=role != "auxiliary_events" and not assets_optional,
        )
        if not dataset_names:
            continue

        for dataset_name in dataset_names:
            actual_schema = config["datasets"][dataset_name].get("schema")
            if actual_schema != expected_schema:
                raise ValueError(
                    f"Dataset role '{role}' points to '{dataset_name}', "
                    f"which uses schema '{actual_schema}'. "
                    f"Expected schema '{expected_schema}'."
                )

    profile = config.get("pipeline", {}).get("feature_profile")
    asset_names = get_dataset_names(config, "assets", required=False)
    if profile == "event_only" and asset_names:
        raise ValueError(
            "feature_profile 'event_only' requires dataset_roles.assets: null."
        )
    if profile == "events_and_assets" and not asset_names:
        raise ValueError(
            "feature_profile 'events_and_assets' requires an assets dataset role."
        )


def validate_city_config(config: dict) -> None:
    """Validate city configuration and canonical dataset roles."""
    validate_config_structure(config)
    validate_dataset_roles(config)
    if not isinstance(config.get("pipeline", {}).get("forecast_refresh_remote", True), bool):
        raise ValueError("forecast_refresh_remote must be true or false.")
    from urbanriskkit.experimental.source_features import source_specs
    source_specs(config)


def validate_source_config(config: dict) -> None:
    """Validate inputs needed by download and intermediate workflows."""
    validate_config_structure(config, allow_draft=True)
