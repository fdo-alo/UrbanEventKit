from __future__ import annotations

from pathlib import Path
import os
import shutil
import tempfile

import geopandas as gpd


from contextvars import ContextVar
from contextlib import contextmanager

_PUBLISHED = ContextVar("published_artifacts", default=None)


@contextmanager
def capture_exports():
    paths = []
    token = _PUBLISHED.set(paths)
    try:
        yield paths
    finally:
        _PUBLISHED.reset(token)


def _published(path):
    paths = _PUBLISHED.get()
    if paths is not None:
        paths.append(Path(path))


def save_gpkg(
    gdf: gpd.GeoDataFrame,
    output_path: str | Path,
    layer: str,
) -> None:
    """
    Save a GeoDataFrame as a GeoPackage layer.
    """
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    fd, temporary = tempfile.mkstemp(dir=output_path.parent, suffix=".gpkg")
    os.close(fd)
    os.unlink(temporary)
    try:
        # Preserve unrelated layers when replacing a single layer.
        if output_path.exists():
            shutil.copy2(output_path, temporary)
        gdf.to_file(temporary, layer=layer, driver="GPKG")
        os.replace(temporary, output_path)
        _published(output_path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def save_csv(frame, output_path, **kwargs):
    """Publish CSV only after the writer closes successfully."""
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=output_path.parent, suffix=".csv")
    os.close(fd)
    try:
        frame.to_csv(temporary, **kwargs)
        os.replace(temporary, output_path)
        _published(output_path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
