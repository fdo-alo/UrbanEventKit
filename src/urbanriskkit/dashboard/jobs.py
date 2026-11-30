from __future__ import annotations

import threading
import traceback
import uuid
import json
import os
import subprocess
import sys
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from urbanriskkit.workflows import WORKFLOW_STEPS, plan_workflow


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class PipelineJob:
    id: str
    city: str
    config_path: str
    selected_steps: list[str]
    planned_steps: list[str]
    overwrite: bool
    step_options: dict[str, dict[str, Any]] = field(default_factory=dict)
    status: str = "queued"
    current_step: str | None = None
    completed_steps: list[str] = field(default_factory=list)
    progress: int = 0
    logs: list[str] = field(default_factory=list)
    error: str | None = None
    created_at: str = field(default_factory=_now)
    started_at: str | None = None
    finished_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["current_step_label"] = (
            WORKFLOW_STEPS[self.current_step].label if self.current_step else None
        )
        data["planned_step_labels"] = [
            WORKFLOW_STEPS[key].label for key in self.planned_steps
        ]
        data["logs"] = self.logs[-200:]
        return data


class JobManager:
    @contextmanager
    def edit_configuration(self, config_path):
        """Serialize configuration edits with job submission for this city."""
        with self._lock:
            target = Path(config_path).resolve()
            if any(job.status in {"queued", "running"} and Path(job.config_path).resolve() == target
                   for job in self._jobs.values()):
                raise ValueError("Wait for the active city job to finish or cancel it before saving sources.")
            yield

    def __init__(self, max_workers: int = 1, state_dir: str | Path | None = None) -> None:
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix="urbanriskkit",
        )
        self._jobs: dict[str, PipelineJob] = {}
        self._lock = threading.Lock()
        self._processes = {}
        self._cancelled = set()
        self._state_dir = Path(state_dir) if state_dir else None
        if self._state_dir:
            self._state_dir.mkdir(parents=True, exist_ok=True)
            for path in self._state_dir.glob("*.json"):
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                    job = PipelineJob(**data)
                    if job.status in {"running", "queued"}:
                        job.status = "interrupted"
                        job.error = "Dashboard stopped during execution. Run again to resume from valid stages."
                        job.finished_at = _now()
                    self._jobs[job.id] = job
                    self._persist(job)
                except (ValueError, OSError, TypeError):
                    continue

    def create_job(
        self,
        *,
        city: str,
        config_path: str | Path,
        selected_steps: list[str],
        overwrite: bool = False,
        step_options: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        selected_for_plan = list(selected_steps)
        if (step_options or {}).get("monthly") and set(selected_steps) & {"monthly_evaluation", "ablation"}:
            selected_for_plan.insert(0, "monthly")
        planned_steps = plan_workflow(config_path, selected_for_plan)
        job = PipelineJob(
            id=uuid.uuid4().hex,
            city=city,
            config_path=str(config_path),
            selected_steps=selected_steps,
            planned_steps=planned_steps,
            overwrite=overwrite,
            step_options=step_options or {},
        )
        with self._lock:
            from urbanriskkit.pipeline_config import load_city_config
            from urbanriskkit.manifests import output_paths
            def write_paths(path, steps):
                config = load_city_config(path)
                expanded = set(steps)
                if "forecast_refresh" in expanded:
                    expanded.update(("download", "intermediate", "forecast"))
                return {p.resolve() for step in expanded for p in output_paths(config, step)}
            desired = write_paths(config_path, planned_steps)
            for existing in self._jobs.values():
                if existing.status in {"running", "queued"}:
                    if Path(existing.config_path).resolve() == Path(config_path).resolve():
                        raise ValueError("This city already has an active job. Wait or cancel it first.")
                    occupied = write_paths(existing.config_path, existing.planned_steps)
                    if desired & occupied:
                        raise ValueError("An active job writes to the same artifact paths.")
            self._jobs[job.id] = job
            self._persist(job)
            self._prune_jobs()
        self._executor.submit(self._run_job, job.id)
        return job.to_dict()

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return job.to_dict() if job else None

    def _run_job(self, job_id: str) -> None:
        self._update(job_id, status="running", started_at=_now())
        job = self._get(job_id)
        total = len(job.planned_steps)

        if total == 0:
            self._append_log(job_id, "All selected stages are already ready.")
            self._update(job_id, status="completed", progress=100, finished_at=_now())
            return

        try:
            for index, step_key in enumerate(job.planned_steps):
                if job_id in self._cancelled:
                    self._update(job_id, status="cancelled", finished_at=_now())
                    return
                self._update(job_id, current_step=step_key, progress=int(index / total * 100))
                self._append_log(job_id, f"Starting: {WORKFLOW_STEPS[step_key].label}")
                self._execute_step(job, step_key)
                if job_id in self._cancelled:
                    self._update(job_id, status="cancelled", finished_at=_now())
                    return
                self._complete_step(job_id, step_key, int((index + 1) / total * 100))
            self._update(job_id, status="completed", current_step=None, progress=100, finished_at=_now())
        except Exception as exc:
            self._append_log(job_id, traceback.format_exc())
            self._update(job_id, status="cancelled" if job_id in self._cancelled else "failed",
                         error=str(exc), finished_at=_now())

    def _execute_step(self, job, step_key):
        command = [sys.executable, "-u", "-m", "urbanriskkit.worker", step_key,
                   job.config_path, json.dumps({"overwrite":job.overwrite, "options":job.step_options.get(step_key)})]
        environment = dict(os.environ)
        package_root = str(Path(__file__).resolve().parents[2])
        environment["PYTHONPATH"] = os.pathsep.join(filter(None, [package_root, environment.get("PYTHONPATH")]))
        environment["PYTHONIOENCODING"] = "utf-8"
        environment["URBANRISKKIT_SUPERVISED_WORKER"] = "1"
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True, encoding="utf-8", errors="replace", env=environment,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        with self._lock:
            self._processes[job.id] = process
            if job.id in self._cancelled:
                process.terminate()
        try:
            for line in process.stdout:
                if line.strip():
                    self._append_log(job.id, line.rstrip())
            if process.wait() != 0 and job.id not in self._cancelled:
                raise RuntimeError(f"Workflow {step_key} failed; see worker log.")
        finally:
            process.stdout.close()
            process.stdin.close()
            with self._lock:
                self._processes.pop(job.id, None)

    def cancel_job(self, job_id):
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            if job.status in {"queued", "running"}:
                self._cancelled.add(job_id)
                process = self._processes.get(job_id)
                if process is not None and process.poll() is None:
                    process.terminate()
            return job.to_dict()

    def _persist(self, job):
        if self._state_dir:
            from urbanriskkit.manifests import atomic_json
            atomic_json(self._state_dir / f"{job.id}.json", asdict(job))

    def _append_log(self, job_id: str, line: str) -> None:
        with self._lock:
            job = self._jobs[job_id]
            job.logs.append(line)
            if len(job.logs) > 500:
                del job.logs[:-500]

    def _complete_step(self, job_id: str, step_key: str, progress: int) -> None:
        with self._lock:
            job = self._jobs[job_id]
            job.completed_steps.append(step_key)
            job.progress = progress
            self._persist(job)

    def _update(self, job_id: str, **changes: Any) -> None:
        with self._lock:
            job = self._jobs[job_id]
            for key, value in changes.items():
                setattr(job, key, value)
            self._persist(job)

    def _get(self, job_id: str) -> PipelineJob:
        with self._lock:
            return self._jobs[job_id]

    def _prune_jobs(self) -> None:
        completed = [
            job_id
            for job_id, job in self._jobs.items()
            if job.status in {"completed", "failed", "cancelled", "interrupted"}
        ]
        for job_id in completed[:-25]:
            self._jobs.pop(job_id, None)
