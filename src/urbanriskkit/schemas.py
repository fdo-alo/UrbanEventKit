from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml


PACKAGE_SCHEMA_ROOT = Path(__file__).resolve().parent / "schema_definitions"
REPOSITORY_SCHEMA_ROOT = Path(__file__).resolve().parents[2] / "config" / "schemas"
DEFAULT_SCHEMA_ROOT = (
    REPOSITORY_SCHEMA_ROOT if REPOSITORY_SCHEMA_ROOT.exists() else PACKAGE_SCHEMA_ROOT
)


@lru_cache(maxsize=None)
def load_schema(
    schema_name: str,
    schema_root: str | Path = DEFAULT_SCHEMA_ROOT,
) -> dict[str, Any]:
    """Load a declarative UrbanRiskKit schema by name."""
    schema_path = Path(schema_root) / f"{schema_name}.yaml"

    if not schema_path.exists():
        raise ValueError(
            f"Unknown schema '{schema_name}'. Expected file: {schema_path}"
        )

    with schema_path.open("r", encoding="utf-8") as file:
        schema = yaml.safe_load(file)

    if not isinstance(schema, dict) or schema.get("name") != schema_name:
        raise ValueError(
            f"Schema file '{schema_path}' must declare name: {schema_name}"
        )

    return schema


def get_required_columns(schema_name: str) -> list[str]:
    """Return columns whose schema entry does not set required to false."""
    columns = load_schema(schema_name).get("columns", {})
    return [
        column_name
        for column_name, rules in columns.items()
        if rules.get("required", True)
    ]
