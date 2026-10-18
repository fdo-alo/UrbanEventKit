from __future__ import annotations
import unittest
import geopandas as gpd
import pandas as pd
from shapely.geometry import Point, box
from urbanriskkit.modeling import split_events_by_date, build_supervised_grid_table_for_cutoff
from urbanriskkit.cleaning import normalize_dataset
from urbanriskkit.temporal import audit_event_timestamps
from urbanriskkit.date_boundaries import cutoff_end_exclusive


class CalendarBoundaryTests(unittest.TestCase):
    def events(self, dates):
        return gpd.GeoDataFrame({"event_date":pd.to_datetime(dates,format="mixed"),
                                 "event_id":[str(i) for i in range(len(dates))]},
                                geometry=[Point(1,1)]*len(dates),crs=3857)

    def test_annual_windows_match_calendar_year_for_midnight_and_one_am(self):
        events=self.events(["2023-12-31 23:59:59.999999999","2024-01-01 00:00:00","2024-01-01 01:00:00",
                            "2024-12-31 23:59:59.999999999","2025-01-01 00:00:00","2025-01-01 01:00:00"])
        _, first=split_events_by_date(events,"event_date","2023-12-31",12)
        _, second=split_events_by_date(events,"event_date","2024-12-31",12)
        self.assertEqual(first.event_id.tolist(),["1","2","3"])
        self.assertEqual(second.event_id.tolist(),["4","5"])
        self.assertFalse(set(first.event_id)&set(second.event_id))
        self.assertEqual(len(first),int(events.event_date.dt.year.eq(2024).sum()))

    def test_monthly_leap_year_end_includes_entire_last_day(self):
        events=self.events(["2024-01-31 18:00","2024-02-01 00:00","2024-02-01 01:00",
                            "2024-02-29 23:59:59.999999999","2024-03-01 00:00"])
        history, future=split_events_by_date(events,"event_date","2024-01-31",1)
        self.assertEqual(history.event_id.tolist(),["0"])
        self.assertEqual(future.event_id.tolist(),["1","2","3"])
        _, unbounded=split_events_by_date(events,"event_date","2024-01-31")
        self.assertEqual(len(history)+len(unbounded),len(events))

    def test_intraday_cutoff_retains_instant_semantics(self):
        events=self.events(["2024-01-01 12:00:00","2024-01-01 12:00:00.000000001"])
        history,future=split_events_by_date(events,"event_date","2024-01-01 12:00:00")
        self.assertEqual(history.event_id.tolist(),["0"])
        self.assertEqual(future.event_id.tolist(),["1"])

    def test_calendar_day_respects_local_dst_boundary(self):
        cutoff=pd.Timestamp("2024-03-10",tz="America/Los_Angeles")
        end=cutoff_end_exclusive(cutoff)
        self.assertEqual(end,pd.Timestamp("2024-03-11",tz="America/Los_Angeles"))
        self.assertEqual(end-cutoff,pd.Timedelta(hours=23))

    def test_features_include_last_day_without_negative_recency(self):
        events=self.events(["2023-12-31 23:00","2024-01-01 00:00","2024-03-31 23:00"])
        boundary=gpd.GeoDataFrame(geometry=[box(0,0,10,10)],crs=3857)
        grid=build_supervised_grid_table_for_cutoff(events,None,boundary,"EPSG:3857","2023-12-31",cell_size=10,future_window_months=3)
        self.assertEqual(grid.event_count.iloc[0],1)
        self.assertEqual(grid.future_event_count.iloc[0],2)
        self.assertEqual(grid.days_since_last_event.iloc[0],0)
        self.assertEqual(grid.future_window_end_exclusive.iloc[0],pd.Timestamp("2024-04-01"))

    def test_timestamp_audit_does_not_treat_simultaneous_incidents_as_duplicates(self):
        frame=self.events(["2024-01-01 00:00","2024-01-01 00:00","2024-01-01 01:00"])
        report=audit_event_timestamps(frame)
        self.assertEqual(report["repeated_timestamp_rows"],1)
        self.assertEqual(report["exact_duplicate_rows"],0)
        self.assertEqual(report["january_first_by_year"]["2024"],{"hour_00":2,"hour_01":1,"midnight_exact":2})
        self.assertEqual(len(frame),3)

    def test_exact_deduplication_is_opt_in_and_preserves_distinct_ids(self):
        source=pd.DataFrame({"event_id":["A","A","B"],"event_date":["2024-01-01 00:00"]*3,
                             "event_type":["Fire"]*3,"x":[1]*3,"y":[1]*3})
        config={"schema":"risk_events","source_city":"test","source_dataset":"events","date_columns":["event_date"],
                "geometry":{"type":"coordinate_columns","longitude_column":"x","latitude_column":"y","crs":"EPSG:3857"}}
        report={}
        self.assertEqual(len(normalize_dataset(source,config,report)),3)
        self.assertEqual(report["timestamp_audit"]["exact_duplicate_rows"],1)
        config["drop_exact_duplicates"]=True
        result=normalize_dataset(source,config,report)
        self.assertEqual(result.event_id.tolist(),["A","B"])
        self.assertEqual(report["removed_exact_duplicates"],1)
        self.assertEqual(report["removed_configured_cleanup"],1)
        self.assertTrue(source.event_date.eq("2024-01-01 00:00").all())


class MidnightAliasTests(unittest.TestCase):
    def config(self):
        return {"schema":"risk_events","source_city":"test","source_dataset":"events",
                "date_columns":["event_date"],"date_formats":{"event_date":"%d-%m-%Y %H:%M"},
                "geometry":{"type":"coordinate_columns","longitude_column":"x","latitude_column":"y","crs":"EPSG:3857"}}

    def source(self, ids, dates):
        return pd.DataFrame({"event_id":ids,"event_date":dates,"event_type":["Fire"]*len(ids),
                             "x":[1]*len(ids),"y":[1]*len(ids)})

    def test_user_example_normalizes_then_removes_alias_automatically(self):
        source=self.source([123,123],["31-12-2024 24:00","01-01-2025 00:00"])
        source.index=[5,5]
        report={}
        result=normalize_dataset(source,self.config(),report)
        self.assertEqual(len(result),1)
        self.assertEqual(result.event_id.iloc[0],"123")
        self.assertEqual(result.event_date.iloc[0],pd.Timestamp("2025-01-01"))
        self.assertEqual(report["normalized_24_hour_dates"]["event_date"],1)
        self.assertEqual(report["removed_equivalent_midnight_rows"],1)
        self.assertEqual(report["rejected_invalid_dates"],0)
        self.assertEqual(source.event_date.iloc[0],"31-12-2024 24:00")
        _, year_2024=split_events_by_date(result,"event_date","2023-12-31",12)
        _, year_2025=split_events_by_date(result,"event_date","2024-12-31",12)
        self.assertEqual(len(year_2024),0)
        self.assertEqual(len(year_2025),1)

    def test_different_ids_and_one_am_are_preserved(self):
        source=self.source([123,124,123],["31-12-2024 24:00","01-01-2025 00:00","01-01-2025 01:00"])
        report={}
        result=normalize_dataset(source,self.config(),report)
        self.assertEqual(len(result),3)
        self.assertEqual(report["removed_equivalent_midnight_rows"],0)
        self.assertEqual(result.event_date.dt.hour.tolist(),[0,0,1])

    def test_same_id_time_with_conflicting_attributes_is_retained(self):
        source=self.source([123,123],["31-12-2024 24:00","01-01-2025 00:00"])
        source.loc[1,"x"]=2
        report={}
        result=normalize_dataset(source,self.config(),report)
        self.assertEqual(len(result),2)
        self.assertEqual(report["midnight_identity_conflict_groups"],1)

    def test_alias_is_detected_without_date_format_in_both_input_orders(self):
        for dates in (["31-12-2024 24:00","01-01-2025 00:00"], ["01-01-2025 00:00","31-12-2024 24:00"]):
            config=self.config()
            config.pop("date_formats")
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                result=normalize_dataset(self.source([123,123],dates),config)
            self.assertEqual(len(result),1)
            self.assertEqual(result.event_date.iloc[0],pd.Timestamp("2025-01-01"))

    def test_rollover_handles_month_leap_and_year_without_pardoning_invalid_times(self):
        from urbanriskkit.cleaning import normalize_dates
        source=pd.DataFrame({"date":["2024-02-29 24:00:00","2024-04-30 24:00:00","2024-12-31 24:00:00",
                                     "2024-12-31 24:01:00","2024-12-31 24:00:01"]})
        result=normalize_dates(source,["date"],{"date":"%Y-%m-%d %H:%M:%S"})
        self.assertEqual(result.date.iloc[:3].tolist(),list(pd.to_datetime(["2024-03-01","2024-05-01","2025-01-01"])))
        self.assertTrue(result.date.iloc[3:].isna().all())

    def test_rollover_accepts_iso_timezone_and_zero_fractional_seconds(self):
        from urbanriskkit.cleaning import normalize_dates
        source=pd.DataFrame({"date":["2024-12-31T24:00:00.000Z","2025-01-01T00:00:00.000Z"]})
        result=normalize_dates(source,["date"],{"date":"ISO8601"})
        self.assertTrue(result.date.eq(pd.Timestamp("2025-01-01",tz="UTC")).all())


if __name__ == "__main__":
    unittest.main()
