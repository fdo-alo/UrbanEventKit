"""Observed coverage and reproducible monthly parameter proposals."""
from pathlib import Path
import pandas as pd
from urbaneventkit.modeling import build_month_end_cutoffs, temporal_target_end
from urbaneventkit.manifests import atomic_json
from urbaneventkit.duplicates import row_duplicate_mask

MONTHLY_KEYS = ("monthly_supervised_start", "monthly_supervised_end", "monthly_future_window_months",
                "monthly_train_end", "monthly_test_year")


def audit_event_timestamps(frame, date_column="event_date"):
    """Describe boundary times without assuming simultaneous events are duplicates."""
    dates = pd.to_datetime(frame[date_column], errors="coerce").dropna()
    jan_first = dates.loc[(dates.dt.month == 1) & (dates.dt.day == 1)]
    boundary_counts = {}
    for year, group in jan_first.groupby(jan_first.dt.year):
        boundary_counts[str(year)] = {"hour_00": int(group.dt.hour.eq(0).sum()),
                                     "hour_01": int(group.dt.hour.eq(1).sum()),
                                     "midnight_exact": int(group.eq(group.dt.normalize()).sum())}
    return {"valid_timestamps":len(dates), "exact_duplicate_rows":int(row_duplicate_mask(frame).sum()),
            "repeated_timestamp_rows":int(dates.duplicated().sum()),
            "midnight_exact_rows":int(dates.eq(dates.dt.normalize()).sum()),
            "hour_counts":{str(k):int(v) for k,v in dates.dt.hour.value_counts().sort_index().items()},
            "january_first_by_year":boundary_counts,
            "interval_convention":"Calendar targets include their first midnight and exclude the next period's first midnight.",
            "interpretation":"00:00 and 01:00 are valid event times. Shared timestamps/IDs are not proof of duplicate incidents; no automatic hour shifts or timezone assumptions are applied."}


def temporal_coverage(dates):
    dates = pd.to_datetime(pd.Series(dates), errors="coerce").dropna()
    if dates.empty:
        raise ValueError("No valid dates for temporal coverage.")
    periods = dates.dt.to_period("M")
    counts = periods.value_counts().reindex(pd.period_range(periods.min(), periods.max(), freq="M"), fill_value=0).sort_index()
    flagged = []
    checks = []
    edge_periods = {periods.min(), periods.max()}
    for period, count in counts.items():
        # Only prior occurrences of this calendar month, excluding partial edges.
        peers = counts.loc[(counts.index.month == period.month) & (counts.index < period)
                           & (counts.index >= period - 12 * 7) & ~counts.index.isin(edge_periods)]
        seasonal = len(peers) >= 3
        neighbours = counts.loc[(counts.index >= period-3) & (counts.index <= period+3)].drop(period)
        reference = peers if seasonal else neighbours.loc[~neighbours.index.isin(edge_periods)]
        median = float(reference.median()) if len(reference) else 0.0
        mad = float((reference - median).abs().median()) if len(reference) else 0.0
        # A count-scale floor keeps zero MAD from hiding isolated anomalies.
        scale = max(1.4826 * mad, median ** 0.5, 1.0)
        reasons = []
        is_edge = period in edge_periods
        if count == 0:
            reasons.append("No records; source completeness unknown")
        elif not is_edge and median >= 10 and count < median * 0.2:
            reasons.append("Abruptly low count relative to the same calendar month in prior years" if seasonal
                           else "Abruptly low count relative to nearby months (insufficient seasonal history)")
        if seasonal and not is_edge and abs(count-median) > 6 * scale:
            reasons.append("Statistical count anomaly relative to the same calendar month in prior years")
        check = {"month":str(period), "reference_method":"same_calendar_month_prior_years" if seasonal else "nearby_months_low_count_only",
                 "reference_months":[str(value) for value in reference.index],
                 "reference_count":len(reference), "seasonal_history_count":len(peers),
                 "reference_median":median, "robust_scale":scale, "partial_edge_month":is_edge}
        checks.append(check)
        if reasons:
            flagged.append({"month":str(period), "count":int(count), "reasons":reasons,
                            "reference_method":check["reference_method"], "reference_median":median,
                            "reference_count":len(reference)})
    return {"start":str(dates.min()), "end":str(dates.max()),
            "monthly_counts":{str(k):int(v) for k,v in counts.items()},
            "yearly_counts":{str(k):int(v) for k,v in dates.dt.year.value_counts().sort_index().items()},
            "anomaly_detection":{"method":"seasonal_prior_years", "minimum_prior_same_months":3,
                                 "lookback_years":7, "robust_threshold":6, "count_scale_floor":"sqrt(reference_median)"},
            "anomaly_checks":checks,
            "suspect_periods":flagged, "partial_edge_months":[str(periods.min()), str(periods.max())],
            "interpretation":"Counts describe observed records, not proven zero incidents. Edge months may be partial; consult source completeness metadata."}


def resolve_monthly_parameters(dates, pipeline):
    coverage = temporal_coverage(dates)
    start, end = pd.Timestamp(coverage["start"]).normalize(), pd.Timestamp(coverage["end"]).normalize()
    raw_horizon = pipeline.get("monthly_future_window_months", 3)
    horizon = int(raw_horizon)
    if horizon <= 0 or float(raw_horizon) != horizon:
        raise ValueError("monthly_future_window_months must be positive.")
    # Default: at least a year of history before the first feature cutoff.
    first = (start + pd.DateOffset(months=12)) + pd.offsets.MonthEnd(0)
    first = pd.Timestamp(pipeline.get("monthly_supervised_start", first))
    requested_end = pd.Timestamp(pipeline.get("monthly_supervised_end", end))
    cutoffs = [c for c in build_month_end_cutoffs(str(first.date()), str(requested_end.date()))
               if c >= start and temporal_target_end(c, horizon) <= end]
    if not cutoffs:
        raise ValueError("No monthly cutoffs have complete observed future windows.")
    test_year = pipeline.get("monthly_test_year")
    if test_year is None:
        candidates = sorted({c.year for c in cutoffs}, reverse=True)
        for year in candidates:
            boundary = pd.Timestamp(year-1, 12, 31)
            if len([c for c in cutoffs if c.year == year]) == 12 and len([c for c in cutoffs if temporal_target_end(c, horizon) <= boundary]) >= 12:
                test_year = year
                break
        if test_year is None:
            raise ValueError("Insufficient coverage to propose 12 training cutoffs and a complete test year; provide reviewed monthly parameters.")
    if float(test_year) != int(test_year):
        raise ValueError("monthly_test_year must be an integer.")
    boundary = pd.Timestamp(pipeline.get("monthly_train_end", f"{int(test_year)-1}-12-31"))
    train = [c for c in cutoffs if temporal_target_end(c, horizon) <= boundary]
    test = [c for c in cutoffs if c.year == int(test_year)]
    if boundary >= pd.Timestamp(int(test_year), 1, 1) or not train or not test:
        raise ValueError("Monthly parameters yield overlapping information, empty training, or empty test windows.")
    return {"monthly_supervised_start":str(cutoffs[0].date()), "monthly_supervised_end":str(cutoffs[-1].date()),
            "monthly_future_window_months":horizon, "monthly_train_end":str(boundary.date()), "monthly_test_year":int(test_year)}, cutoffs, coverage


def temporal_report_path(config):
    root = Path(config.get("_project_root", Path.cwd()))
    return root / "outputs" / "reports" / config.get("city", "city") / "monthly_parameters.json"


def warn_temporal_coverage(dates):
    coverage = temporal_coverage(dates)
    if coverage["suspect_periods"]:
        print(f"WARNING: temporal coverage has {len(coverage['suspect_periods'])} suspect periods; records are retained. {coverage['suspect_periods']}")
    return coverage
