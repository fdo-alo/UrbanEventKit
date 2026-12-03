# src/urbaneventkit/weather.py

from __future__ import annotations

from urbaneventkit.io import resolve_local_path
from urbaneventkit.date_boundaries import cutoff_reference_time

import numpy as np
import pandas as pd


DEFAULT_WEATHER_COLUMNS = [
    "STATION",
    "DATE",
    "LATITUDE",
    "LONGITUDE",
    "ELEVATION",
    "NAME",
    "PRCP",
    "TMAX",
    "TMIN",
    "WT01",
    "WT03",
    "WT16",
    "WT18",
]


def load_daily_weather(weather_config: dict) -> pd.DataFrame:
    """
    Load and normalize NCEI Daily Summaries weather data.

    Expected units from NCEI Daily Summaries:
        PRCP: tenths of millimeters
        TMAX/TMIN: tenths of degrees Celsius
    """
    local_path = resolve_local_path(weather_config)

    if not local_path.exists():
        raise FileNotFoundError(f"Weather file not found: {local_path}")

    available_columns = weather_config.get(
        "usecols",
        DEFAULT_WEATHER_COLUMNS,
    )

    weather = pd.read_csv(
        local_path,
        usecols=lambda column: column in available_columns,
        low_memory=False,
    )

    required_columns = ["DATE", "PRCP"]

    missing_columns = [
        column for column in required_columns
        if column not in weather.columns
    ]

    if missing_columns:
        raise ValueError(
            f"Missing required weather columns: {missing_columns}"
        )

    weather = weather.copy()

    weather["date"] = pd.to_datetime(
        weather["DATE"],
        errors="coerce",
        format=weather_config.get("date_format"),
    )

    weather = weather.loc[
        weather["date"].notna()
    ].copy()

    weather["precip_mm"] = (
        pd.to_numeric(weather["PRCP"], errors="coerce")
        .fillna(0.0)
        / 10.0
    )

    if "TMAX" in weather.columns:
        weather["tmax_c"] = (
            pd.to_numeric(weather["TMAX"], errors="coerce")
            / 10.0
        )
    else:
        weather["tmax_c"] = np.nan

    if "TMIN" in weather.columns:
        weather["tmin_c"] = (
            pd.to_numeric(weather["TMIN"], errors="coerce")
            / 10.0
        )
    else:
        weather["tmin_c"] = np.nan

    weather["tavg_est_c"] = (
        weather["tmax_c"] + weather["tmin_c"]
    ) / 2.0

    # Weather type flags. In NCEI daily summaries, non-null WTxx usually
    # indicates that the weather type occurred on that day.
    weather["fog_flag"] = (
        weather["WT01"].notna().astype(int)
        if "WT01" in weather.columns
        else 0
    )

    weather["thunder_flag"] = (
        weather["WT03"].notna().astype(int)
        if "WT03" in weather.columns
        else 0
    )

    weather["rain_flag"] = (
        weather["WT16"].notna().astype(int)
        if "WT16" in weather.columns
        else (weather["precip_mm"] > 0).astype(int)
    )

    weather["snow_flag"] = (
        weather["WT18"].notna().astype(int)
        if "WT18" in weather.columns
        else 0
    )

    weather = weather.sort_values("date").reset_index(drop=True)

    return weather


def summarize_weather_before_cutoff(
    weather: pd.DataFrame,
    cutoff_date: str | pd.Timestamp,
) -> dict[str, float]:
    """
    Summarize weather conditions before a temporal cutoff.

    These features are global city-level features for the cutoff date.
    They must only use weather data on or before cutoff_date.
    """
    cutoff_date = cutoff_reference_time(cutoff_date)

    weather = weather.copy()
    weather["date"] = pd.to_datetime(
        weather["date"],
        errors="coerce",
    )

    weather = weather.loc[
        weather["date"].notna()
        & (weather["date"] <= cutoff_date)
    ].copy()

    if weather.empty:
        return _empty_weather_summary()

    weather["precip_mm"] = pd.to_numeric(
        weather["precip_mm"],
        errors="coerce",
    ).fillna(0.0)

    def window(days: int) -> pd.DataFrame:
        start_date = cutoff_date - pd.Timedelta(days=days)
        return weather.loc[
            weather["date"] > start_date
        ].copy()

    def precip_sum(days: int) -> float:
        return float(window(days)["precip_mm"].sum())

    def rain_days(days: int) -> int:
        data = window(days)
        return int((data["precip_mm"] > 0).sum())

    def max_precip(days: int) -> float:
        data = window(days)
        if data.empty:
            return 0.0
        return float(data["precip_mm"].max())

    def mean_column(days: int, column: str) -> float:
        if column not in weather.columns:
            return np.nan

        data = window(days)

        if data.empty:
            return np.nan

        return float(
            pd.to_numeric(data[column], errors="coerce").mean()
        )

    rainy_days = weather.loc[
        weather["precip_mm"] > 0,
        "date",
    ]

    if rainy_days.empty:
        days_since_last_precip = np.nan
    else:
        last_precip_date = rainy_days.max()
        days_since_last_precip = int(
            (cutoff_date - last_precip_date).days
        )

    # Threshold can be tuned later. 10 mm/day is a useful first proxy for
    # a heavier rainfall day in this context.
    heavy_rain_days = weather.loc[
        weather["precip_mm"] >= 10.0,
        "date",
    ]

    if heavy_rain_days.empty:
        days_since_last_heavy_precip = np.nan
    else:
        last_heavy_precip_date = heavy_rain_days.max()
        days_since_last_heavy_precip = int(
            (cutoff_date - last_heavy_precip_date).days
        )

    weather_30d = window(30)

    return {
        "precip_mm_1d": precip_sum(1),
        "precip_mm_3d": precip_sum(3),
        "precip_mm_7d": precip_sum(7),
        "precip_mm_30d": precip_sum(30),
        "precip_mm_90d": precip_sum(90),
        "precip_mm_365d": precip_sum(365),
        "rain_days_7d": rain_days(7),
        "rain_days_30d": rain_days(30),
        "rain_days_90d": rain_days(90),
        "max_precip_mm_1d_30d": max_precip(30),
        "max_precip_mm_1d_90d": max_precip(90),
        "days_since_last_precip": days_since_last_precip,
        "days_since_last_heavy_precip": days_since_last_heavy_precip,
        "tmax_c_mean_30d": mean_column(30, "tmax_c"),
        "tmin_c_mean_30d": mean_column(30, "tmin_c"),
        "tavg_est_c_mean_30d": mean_column(30, "tavg_est_c"),
        "fog_days_30d": int(weather_30d["fog_flag"].sum())
        if "fog_flag" in weather_30d.columns
        else 0,
        "thunder_days_30d": int(weather_30d["thunder_flag"].sum())
        if "thunder_flag" in weather_30d.columns
        else 0,
        "rain_flag_days_30d": int(weather_30d["rain_flag"].sum())
        if "rain_flag" in weather_30d.columns
        else rain_days(30),
    }


def _empty_weather_summary() -> dict[str, float]:
    """
    Return an empty weather summary with stable output columns.
    """
    return {
        "precip_mm_1d": 0.0,
        "precip_mm_3d": 0.0,
        "precip_mm_7d": 0.0,
        "precip_mm_30d": 0.0,
        "precip_mm_90d": 0.0,
        "precip_mm_365d": 0.0,
        "rain_days_7d": 0,
        "rain_days_30d": 0,
        "rain_days_90d": 0,
        "max_precip_mm_1d_30d": 0.0,
        "max_precip_mm_1d_90d": 0.0,
        "days_since_last_precip": np.nan,
        "days_since_last_heavy_precip": np.nan,
        "tmax_c_mean_30d": np.nan,
        "tmin_c_mean_30d": np.nan,
        "tavg_est_c_mean_30d": np.nan,
        "fog_days_30d": 0,
        "thunder_days_30d": 0,
        "rain_flag_days_30d": 0,
    }


def build_weather_features_by_cutoff(
    weather: pd.DataFrame,
    cutoff_dates: list[str | pd.Timestamp],
) -> pd.DataFrame:
    """
    Build one weather feature row per cutoff date.
    """
    rows = []

    for cutoff_date in cutoff_dates:
        cutoff_timestamp = pd.Timestamp(cutoff_date)

        summary = summarize_weather_before_cutoff(
            weather=weather,
            cutoff_date=cutoff_timestamp,
        )

        summary["cutoff_date"] = cutoff_timestamp

        rows.append(summary)

    return pd.DataFrame(rows)


def add_weather_features_to_supervised_table(
    supervised_table: pd.DataFrame,
    weather_features: pd.DataFrame,
) -> pd.DataFrame:
    """
    Add weather features to a supervised grid table by cutoff_date.

    Weather features are city-level temporal features, so every grid cell
    within the same cutoff receives the same weather summary.
    """
    supervised_table = supervised_table.copy()
    weather_features = weather_features.copy()

    if "cutoff_date" not in supervised_table.columns:
        raise ValueError("Supervised table is missing cutoff_date.")

    if "cutoff_date" not in weather_features.columns:
        raise ValueError("Weather features are missing cutoff_date.")

    supervised_table["cutoff_date"] = pd.to_datetime(
        supervised_table["cutoff_date"],
        errors="coerce",
    )

    weather_features["cutoff_date"] = pd.to_datetime(
        weather_features["cutoff_date"],
        errors="coerce",
    )

    merged = supervised_table.merge(
        weather_features,
        on="cutoff_date",
        how="left",
    )

    return merged