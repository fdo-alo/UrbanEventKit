"""Resolve the workspace used by the runner's local interfaces."""

import os
from pathlib import Path


def resolve_project_root(
    project_root: str | Path | None = None,
    *,
    fallback: Path | None = None,
) -> Path:
    configured = project_root or os.environ.get("URBANEVENTKIT_PROJECT_ROOT")
    if configured:
        return Path(configured).resolve()
    current = Path.cwd()
    if fallback is not None and not (current / "config" / "cities").is_dir():
        return fallback.resolve()
    return current
