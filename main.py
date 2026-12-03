"""Compatibility entry point for running UrbanEventKit from a checkout."""

from pathlib import Path


if __name__ == "__main__":
    try:
        from urbaneventkit_runner.cli import main
    except ModuleNotFoundError as exc:
        if exc.name != "urbaneventkit_runner":
            raise
        raise SystemExit('Install the runner with: python -m pip install -e . -e ./runner') from exc

    raise SystemExit(main(default_project_root=Path(__file__).resolve().parent))
