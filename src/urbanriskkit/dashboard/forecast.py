"""Forecast summaries, offline SVG map and supervised refresh scheduling."""
import html
import json
from pathlib import Path
import threading

from urbanriskkit.pipeline_config import get_pipeline_path, load_city_config


def read_report(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def forecast_view(config):
    from urbanriskkit.manifests import manifest_valid
    report = read_report(get_pipeline_path(config, "forecast_report"))
    validation = read_report(get_pipeline_path(config, "forecast_validation_report"))
    history = get_pipeline_path(config, "forecast_report").parent / "forecast_history"
    runs = []
    if history.is_dir():
        for folder in sorted(history.iterdir(), reverse=True):
            saved = read_report(folder / "report.json")
            if saved and (folder / "forecast.gpkg").is_file():
                runs.append({"run_id": folder.name, "start": saved.get("forecast_start"), "end": saved.get("forecast_end_exclusive")})
    metrics = []
    if validation:
        for item in [validation["prospective"], *validation.get("backtests", [])]:
            for row in item.get("metrics", []):
                if row["top_fraction"] == .1:
                    metrics.append({**row, "start": item["forecast_start"],
                                    "evaluation": "Published" if item is validation["prospective"] else "Backtest"})
    return {"report": report, "validation": validation, "runs": runs, "metrics": metrics,
            "current": manifest_valid(config, "forecast"),
            "validation_current": manifest_valid(config, "forecast_validation"),
            "refresh": read_report(get_pipeline_path(config, "forecast_refresh_report"))}


def forecast_svg(config, run_id=None):
    import geopandas as gpd
    from urbanriskkit.forecast_validation import selected_forecast_path
    path = selected_forecast_path(config, {"forecast_validation_run_id": run_id})
    if not path.is_file():
        raise FileNotFoundError(path)
    grid = gpd.read_file(path, layer="forecast")
    minx, miny, maxx, maxy = grid.total_bounds
    scale = min(780 / max(maxx-minx, 1), 500 / max(maxy-miny, 1))
    def coordinates(ring):
        return " ".join(f"{10+(x-minx)*scale:.2f},{10+(maxy-y)*scale:.2f}" for x,y,*_ in ring.coords)
    ranks = grid.estimated_event_count.rank(pct=True)
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 520" role="img"><title>Estimated future event counts by saved grid cell</title><rect width="800" height="520" fill="#f4f7fb"/>']
    for index, row in grid.iterrows():
        color = "#e5eaf0" if row.estimated_event_count == 0 else ("#fec44f" if ranks.loc[index] < .8 else "#ec7014" if ranks.loc[index] < .95 else "#993404")
        geometry = row.geometry
        polygons = list(geometry.geoms) if geometry.geom_type == "MultiPolygon" else [geometry]
        for polygon in polygons:
            rings = [polygon.exterior, *polygon.interiors]
            path_data = " ".join("M " + coordinates(ring) + " Z" for ring in rings)
            title = html.escape(f"{row.grid_id}: {row.estimated_event_count:.3f} expected events; priority {row.priority_rank}")
            parts.append(f'<path d="{path_data}" fill="{color}" fill-rule="evenodd" stroke="#fff" stroke-width=".15"><title>{title}</title></path>')
    parts.append("</svg>")
    return "".join(parts)


class ForecastMonitors:
    """Queue refreshes through the shared JobManager to respect city job locks."""
    def __init__(self, jobs):
        self.jobs = jobs
        self.lock = threading.Lock()
        self.monitors = {}

    def state(self, city):
        with self.lock:
            entry = self.monitors.get(city)
            return {"running": bool(entry and not entry["stop"].is_set()),
                    "interval": entry["interval"] if entry else None,
                    "last_job": entry.get("last_job") if entry else None,
                    "error": entry.get("error") if entry else None}

    def start(self, city, config_path, interval=300):
        from urbanriskkit.forecasting import positive_integer
        interval = positive_integer(interval, "poll_seconds")
        if interval < 30:
            raise ValueError("Choose a polling interval of at least 30 seconds.")
        with self.lock:
            if city in self.monitors and not self.monitors[city]["stop"].is_set():
                raise ValueError("Automatic refresh is already running.")
            entry = {"stop": threading.Event(), "interval": interval}
            self.monitors[city] = entry
        def loop():
            while not entry["stop"].is_set():
                try:
                    job = self.jobs.create_job(city=city, config_path=config_path, selected_steps=["forecast_refresh"])
                    entry.update(last_job=job["id"], error=None)
                except Exception as exc:
                    entry["error"] = str(exc)
                entry["stop"].wait(interval)
        threading.Thread(target=loop, name=f"forecast-monitor-{city}", daemon=True).start()

    def stop(self, city):
        with self.lock:
            if city in self.monitors:
                self.monitors[city]["stop"].set()
        # An already queued/running refresh keeps the ordinary job cancellation flow.
