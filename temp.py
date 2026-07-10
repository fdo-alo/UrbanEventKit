import pandas as pd

weather_path = "data_raw/san_francisco/weather/USW00023272_daily_summaries.csv"

weather = pd.read_csv(weather_path)

print(weather.shape)
print(weather.columns.tolist())
print(weather.head())
print(weather.tail())

weather["DATE"] = pd.to_datetime(weather["DATE"], errors="coerce")

print(weather["DATE"].min())
print(weather["DATE"].max())

columns_to_check = [
    column for column in ["PRCP", "TAVG", "TMAX", "TMIN"]
    if column in weather.columns
]

print(weather[columns_to_check].describe())
print(weather[columns_to_check].isna().sum())