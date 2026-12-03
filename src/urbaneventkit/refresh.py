"""Polling lifecycle for local files and configured remote snapshots."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import math
from pathlib import Path
import time

from urbaneventkit.manifests import atomic_json, manifest_valid
from urbaneventkit.pipeline_config import load_city_config, get_pipeline_path
from urbaneventkit.workflows import run_workflow_step


@contextmanager
def _refresh_lock(path):
    """OS releases this advisory lock even when the polling process crashes."""
    import os
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        stream.seek(0)
        if not stream.read(1):
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            acquire = lambda: msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            release = lambda: msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            acquire = lambda: fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            release = lambda: fcntl.flock(stream, fcntl.LOCK_UN)
        try:
            acquire()
        except OSError as exc:
            raise RuntimeError("A forecast refresh is already running for this city.") from exc
        try:
            yield
        finally:
            stream.seek(0)
            release()


def refresh_forecast(config_path):
    """Check remote snapshots, rebuild stale dependencies, then forecast if needed."""
    config = load_city_config(config_path)
    root = Path(config["_project_root"]) / "outputs" / "reports" / config.get("city", "city")
    with _refresh_lock(root / "forecast_refresh.lock"):
        remote = config.get("pipeline", {}).get("forecast_refresh_remote", True)
        if not isinstance(remote, bool):
            raise ValueError("forecast_refresh_remote must be true or false.")
        record = {"checked_at": datetime.now(timezone.utc).isoformat(), "status": "running",
                  "source_policy": "check_remote" if remote else "reuse_existing_files",
                  "remote_updates_checked": False}
        try:
            # Force source checks, but identical downloads retain their file identity.
            # Do not rewrite the download manifest on unchanged polls: descendants
            # include its identity in their provenance.
            from urbaneventkit.pipelines.core import run_download
            run_download(config_path, overwrite=remote)
            record["remote_updates_checked"] = remote
            config = load_city_config(config_path)
            if not manifest_valid(config, "download"):
                run_workflow_step("download", config_path)
            for step in ("intermediate", "forecast"):
                run_workflow_step(step, config_path)
            record.update(status="complete")
        except Exception as exc:
            record.update(status="failed", error=str(exc))
            raise
        finally:
            record["finished_at"] = datetime.now(timezone.utc).isoformat()
            atomic_json(get_pipeline_path(config, "forecast_refresh_report"), record)
    return record


def watch_forecast(config_path, poll_seconds=300, *, stop_event=None):
    """Run until Ctrl+C (or a supplied event); retry failed cycles on next poll."""
    interval = float(poll_seconds)
    if not math.isfinite(interval) or interval <= 0:
        raise ValueError("poll_seconds must be finite and positive.")
    while stop_event is None or not stop_event.is_set():
        try:
            refresh_forecast(config_path)
        except Exception as exc:
            print(f"Forecast refresh failed; retrying in {interval:g}s: {exc}", flush=True)
        if stop_event is not None:
            stop_event.wait(interval)
        else:
            time.sleep(interval)
