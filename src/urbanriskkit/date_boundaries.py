"""Shared date-cutoff semantics; source timestamps are never shifted."""
import pandas as pd


def cutoff_end_exclusive(value):
    """A midnight cutoff denotes its whole calendar day; intraday times are exact.

    Calendar windows use [start, end), including 00:00 and 01:00 exactly once
    at adjacent period boundaries. DateOffset preserves local calendar days.
    """
    timestamp = pd.Timestamp(value)
    if pd.isna(timestamp):
        raise ValueError("Cutoff cannot be missing.")
    if timestamp == timestamp.normalize():
        return timestamp + pd.DateOffset(days=1)
    return timestamp + pd.Timedelta(nanoseconds=1)


def cutoff_reference_time(value):
    return cutoff_end_exclusive(value) - pd.Timedelta(nanoseconds=1)
