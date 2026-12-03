"""Coverage policies for rolling event counts in monthly experiments."""

from datetime import date, datetime
import re

import pandas as pd


COVERAGE_ACTIONS = {"warn", "mask", "error"}
DEFAULT_COVERAGE_POLICY = {"action": "warn", "min_coverage": 1.0}


def _calendar_date(value):
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    raise ValueError("interval dates must be valid calendar dates in YYYY-MM-DD format")


def normalize_coverage_policy(policy, source):
    """Validate YAML settings and return JSON-compatible inclusive intervals."""
    if not isinstance(policy, dict) or set(policy) - {"action", "min_coverage", "intervals"}:
        raise ValueError(f"Source {source}: temporal_coverage accepts action, min_coverage and intervals.")
    action = policy.get("action", DEFAULT_COVERAGE_POLICY["action"])
    if not isinstance(action, str) or action not in COVERAGE_ACTIONS:
        raise ValueError(f"Source {source}: temporal_coverage action must be one of {sorted(COVERAGE_ACTIONS)}.")
    minimum = policy.get("min_coverage", DEFAULT_COVERAGE_POLICY["min_coverage"])
    if type(minimum) not in (int, float) or not 0 < minimum <= 1:
        raise ValueError(f"Source {source}: temporal_coverage min_coverage must be greater than 0 and at most 1.")
    result = {"action": action, "min_coverage": float(minimum)}
    if "intervals" not in policy:
        return result
    intervals = policy["intervals"]
    if not isinstance(intervals, list):
        raise ValueError(f"Source {source}: temporal_coverage intervals must be a list.")
    result["intervals"] = []
    for interval in intervals:
        try:
            if not isinstance(interval, dict) or set(interval) != {"start", "end"}:
                raise ValueError("each interval requires a start and end date")
            start, end = _calendar_date(interval["start"]), _calendar_date(interval["end"])
            if start > end:
                raise ValueError("interval start must be on or before end")
        except ValueError as exc:
            raise ValueError(f"Source {source}: temporal_coverage {exc}.") from exc
        result["intervals"].append({"start": start.isoformat(), "end": end.isoformat()})
    return result


def assess_window_coverage(source, cutoff, start, end, policy):
    """Measure the union of declared intervals inside the count window [start, end)."""
    intervals = policy.get("intervals")
    covered_days = fraction = meets_minimum = None
    minimum = policy.get("min_coverage", DEFAULT_COVERAGE_POLICY["min_coverage"])
    action = policy.get("action", DEFAULT_COVERAGE_POLICY["action"])
    duration = end - start
    status = "unknown"
    if intervals is not None:
        covered = pd.Timedelta(0)
        cursor = start
        for interval in sorted(intervals, key=lambda item: item["start"]):
            left = pd.Timestamp(interval["start"], tz=end.tz)
            right = pd.Timestamp(interval["end"], tz=end.tz) + pd.DateOffset(days=1)
            overlap_start = max(cursor, left)
            overlap_end = min(end, right)
            if overlap_end > overlap_start:
                covered += overlap_end - overlap_start
                cursor = overlap_end
        covered_days = covered / pd.Timedelta(days=1)
        fraction = covered / duration
        status = "complete" if covered == duration else "partial"
        meets_minimum = fraction >= minimum

    return {
        "source": source,
        "cutoff": pd.Timestamp(cutoff).isoformat(),
        "window_start": start.isoformat(),
        "window_end_exclusive": end.isoformat(),
        "window_days": int(duration / pd.Timedelta(days=1)),
        "covered_days": covered_days,
        "coverage_fraction": fraction,
        "evidence": "declared_intervals" if intervals is not None else "undeclared",
        "status": status,
        "min_coverage": minimum,
        "meets_minimum": meets_minimum,
        "configured_action": action,
        "applied_action": None if meets_minimum else action,
    }
