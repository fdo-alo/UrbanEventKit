from pathlib import Path
import geopandas as gpd
import pandas as pd
import requests
import os
import tempfile
import filecmp
import time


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
        chunksize = dataset_config.get("csv_chunksize")
        read_options = {}
        if dataset_config.get("read_columns"):
            read_options["usecols"] = dataset_config["read_columns"]
        if not chunksize:
            return pd.read_csv(path, **read_options)
        from urbaneventkit.cleaning import apply_row_filters
        frames = []
        original_rows = 0
        with pd.read_csv(path, chunksize=int(chunksize), **read_options) as chunks:
            for chunk in chunks:
                original_rows += len(chunk)
                frames.append(apply_row_filters(chunk, dataset_config.get("row_filters")))
        result = pd.concat(frames, ignore_index=True) if frames else pd.read_csv(path, nrows=0, **read_options)
        result.attrs["read_original_rows"] = original_rows
        return result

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

    fd, temporary = tempfile.mkstemp(dir=local_path.parent, suffix=".download")
    try:
        with os.fdopen(fd, "wb") as stream:
            for attempt in range(1, 4):
                try:
                    # Discard any partial response before retrying the same snapshot.
                    stream.seek(0)
                    stream.truncate()
                    with requests.get(url, timeout=60, stream=True) as response:
                        response.raise_for_status()
                        for chunk in response.iter_content(chunk_size=1024*1024):
                            stream.write(chunk)
                    break
                except (requests.ConnectionError, requests.Timeout) as exc:
                    if attempt == 3:
                        retained = (f"Existing local file retained: {local_path}." if local_path.is_file()
                                    else "No local replacement was published.")
                        raise requests.ConnectionError(
                            f"Source download failed after 3 attempts: {url}. "
                            f"The connection was interrupted or timed out. {retained} "
                            "Retry source refresh later; generating a forecast from existing local inputs "
                            "does not require source refresh."
                        ) from exc
                    print(f"Source connection failed; retrying download ({attempt}/3): {url}", flush=True)
                    time.sleep(attempt)
        # Polling an unchanged remote snapshot must not invalidate all outputs.
        if local_path.is_file() and filecmp.cmp(temporary, local_path, shallow=False):
            print(f"Remote dataset unchanged: {local_path}")
        else:
            os.replace(temporary, local_path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    print(f"Downloaded: {local_path}")

    return local_path
