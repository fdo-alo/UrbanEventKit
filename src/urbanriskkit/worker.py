"""Isolated dashboard worker; usable by future processing-provider adapters."""
import json
import sys
import os
import threading
from urbanriskkit.workflows import run_workflow_step


def _watch_parent():
    # EOF means the dashboard closed its supervision pipe or exited unexpectedly.
    os.read(sys.stdin.fileno(), 1)
    os._exit(130)


def main():
    if os.environ.get("URBANRISKKIT_SUPERVISED_WORKER") == "1":
        threading.Thread(target=_watch_parent, daemon=True).start()
    step, config, arguments = sys.argv[1:]
    run_workflow_step(step, config, **json.loads(arguments))


if __name__ == "__main__":
    main()
