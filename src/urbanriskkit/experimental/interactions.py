import numpy as np
import pandas as pd


def add_trash_weather_interaction_features(
    table: pd.DataFrame,
) -> pd.DataFrame:
    """
    Add interaction features between trash-related 311 activity and rainfall.

    These features represent the hypothesis that flood/drainage risk increases
    when recent rainfall coincides with local trash/blockage indicators.
    """
    table = table.copy()

    required_columns = [
        "trash_event_count_90d",
        "trash_event_count_1y",
        "trash_event_count_3y",
        "trash_per_asset",
        "precip_mm_30d",
        "precip_mm_90d",
        "rain_days_30d",
        "max_precip_mm_1d_30d",
    ]

    missing_columns = [
        column for column in required_columns
        if column not in table.columns
    ]

    if missing_columns:
        raise ValueError(
            f"Missing columns for trash-weather interactions: {missing_columns}"
        )

    table["trash_rain_30d_interaction"] = (
        table["trash_event_count_90d"]
        * table["precip_mm_30d"]
    )

    table["trash_rain_90d_interaction"] = (
        table["trash_event_count_1y"]
        * table["precip_mm_90d"]
    )

    table["trash_heavy_rain_interaction"] = (
        table["trash_event_count_90d"]
        * table["max_precip_mm_1d_30d"]
    )

    table["trash_per_asset_rain_30d"] = (
        table["trash_per_asset"]
        * table["precip_mm_30d"]
    )

    table["recent_trash_rain_days_30d"] = (
        table["trash_event_count_90d"]
        * table["rain_days_30d"]
    )

    table["log_trash_event_count_90d"] = np.log1p(
        table["trash_event_count_90d"]
    )

    table["log_precip_mm_30d"] = np.log1p(
        table["precip_mm_30d"]
    )

    table["log_trash_rain_30d_interaction"] = (
        table["log_trash_event_count_90d"]
        * table["log_precip_mm_30d"]
    )

    return table