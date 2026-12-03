"""Public entry points for running UrbanEventKit from Python."""

from urbaneventkit.cleaning import normalize_dataset
from urbaneventkit.experimental.source_features import (
    STRATEGIES,
    ablation_sets,
    feature_catalog,
    source_specs,
)
from urbaneventkit.forecast_validation import selected_forecast_path
from urbaneventkit.forecasting import positive_integer
from urbaneventkit.io import resolve_local_path
from urbaneventkit.manifests import atomic_json, manifest_valid, output_paths
from urbaneventkit.pipeline_config import get_city_config_path, get_pipeline_path, load_city_config
from urbaneventkit.pipelines.core import run_core_pipeline
from urbaneventkit.refresh import refresh_forecast, watch_forecast
from urbaneventkit.schemas import load_schema
from urbaneventkit.status import (
    inspect_cities,
    inspect_city_config,
    list_city_configs,
    validate_managed_paths,
)
from urbaneventkit.temporal import MONTHLY_KEYS
from urbaneventkit.validation import validate_city_config, validate_dataset, validate_source_config
from urbaneventkit.workflows import (
    WORKFLOW_PRESETS,
    plan_workflow,
    resolve_workflow_steps,
    run_workflow_step,
    workflow_catalog,
)

__all__ = [
    "MONTHLY_KEYS",
    "STRATEGIES",
    "WORKFLOW_PRESETS",
    "ablation_sets",
    "atomic_json",
    "feature_catalog",
    "get_city_config_path",
    "get_pipeline_path",
    "inspect_cities",
    "inspect_city_config",
    "list_city_configs",
    "load_city_config",
    "load_schema",
    "manifest_valid",
    "normalize_dataset",
    "output_paths",
    "plan_workflow",
    "positive_integer",
    "refresh_forecast",
    "resolve_local_path",
    "resolve_workflow_steps",
    "run_core_pipeline",
    "run_workflow_step",
    "selected_forecast_path",
    "source_specs",
    "validate_city_config",
    "validate_dataset",
    "validate_managed_paths",
    "validate_source_config",
    "watch_forecast",
    "workflow_catalog",
]
