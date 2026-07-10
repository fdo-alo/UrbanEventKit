from __future__ import annotations

from pathlib import Path

import geopandas as gpd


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

    gdf.to_file(
        output_path,
        layer=layer,
        driver="GPKG",
    )