"""Duplicate comparisons for scalar and nested source attributes.

Only the temporary comparison table is frozen; original values, geometries,
CRS and column types remain intact in returned frames.
"""
from collections.abc import Mapping
import numpy as np
import pandas as pd


def _freeze_nested(value):
    if isinstance(value, Mapping):
        return ("mapping", frozenset((_freeze_nested(key), _freeze_nested(item)) for key,item in value.items()))
    if isinstance(value, list):
        return ("list", tuple(_freeze_nested(item) for item in value))
    if isinstance(value, tuple):
        return ("tuple", tuple(_freeze_nested(item) for item in value))
    if isinstance(value, (set, frozenset)):
        return ("set", frozenset(_freeze_nested(item) for item in value))
    if isinstance(value, np.ndarray):
        return ("ndarray", str(value.dtype), value.shape, _freeze_nested(value.tolist()))
    return value


def row_duplicate_mask(frame, subset=None, keep="first"):
    """Match nested mappings by contents and lists by ordered contents."""
    comparison = pd.DataFrame(frame if subset is None else frame[list(subset)]).copy()
    for column in comparison:
        values = comparison[column]
        if values.dtype == object and pd.api.types.infer_dtype(values, skipna=True) in {"mixed", "mixed-integer", "unknown-array"}:
            comparison[column] = values.map(_freeze_nested)
    return comparison.duplicated(keep=keep)


def drop_duplicate_rows(frame, subset=None):
    return frame.loc[~row_duplicate_mask(frame, subset=subset)].copy()
