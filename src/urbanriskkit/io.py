from pathlib import Path
import geopandas as gpd
import pandas as pd
import requests


def resolve_local_path(dataset_config: dict) -> Path:
    """Resolve a dataset path against the project that owns its city config."""
    path = Path(dataset_config["local_path"])
    if path.is_absolute():
        return path
    project_root = Path(dataset_config.get("_project_root", Path.cwd()))
    return project_root / path


def load_dataset(dataset_config: dict):
    path = resolve_local_path(dataset_config)
    file_format = dataset_config["format"]

    if file_format == "geojson":
        return gpd.read_file(path)

    if file_format == "gpkg":
        layer = dataset_config.get("layer")
        return gpd.read_file(path, layer=layer)

    if file_format == "csv":
        return pd.read_csv(path)

    raise ValueError(f"Unsupported dataset format: {file_format}")

def download_dataset(dataset_config: dict, overwrite: bool = False):
    local_path = resolve_local_path(dataset_config)

    if "source_url" not in dataset_config:
        if not local_path.exists():
            raise FileNotFoundError(
                f"Local dataset does not exist and has no source_url: {local_path}"
            )
        print(f"Using local dataset: {local_path}")
        return local_path

    url = dataset_config["source_url"]

    local_path.parent.mkdir(parents=True, exist_ok=True)

    if local_path.exists() and not overwrite:
        print(f"Skipping existing file: {local_path}")
        return local_path

    response = requests.get(url, timeout=60)
    response.raise_for_status()

    local_path.write_bytes(response.content)
    print(f"Downloaded: {local_path}")

    return local_path
