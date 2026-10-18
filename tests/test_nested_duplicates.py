from __future__ import annotations
import copy
import unittest
import geopandas as gpd
import pandas as pd
import numpy as np
from shapely.geometry import Point
from urbanriskkit.duplicates import row_duplicate_mask, drop_duplicate_rows
from urbanriskkit.cleaning import normalize_dataset, apply_row_cleanup
from urbanriskkit.temporal import audit_event_timestamps


class NestedDuplicateTests(unittest.TestCase):
    def test_nested_mapping_order_does_not_change_equality_or_source_values(self):
        left={"point":{"coordinates":[-122,37],"type":"Point"},"tags":["a",{"b":2}]}
        right={"tags":["a",{"b":2}],"point":{"type":"Point","coordinates":[-122,37]}}
        frame=pd.DataFrame({"id":[1,1,1,2],"payload":[left,right,{"tags":[{"b":2},"a"],"point":left["point"]},left]})
        original=copy.deepcopy(frame.payload.tolist())
        self.assertEqual(row_duplicate_mask(frame).tolist(),[False,True,False,False])
        self.assertEqual(len(drop_duplicate_rows(frame)),3)
        self.assertEqual(frame.payload.tolist(),original)
        self.assertIsInstance(frame.payload.iloc[0],dict)
        self.assertEqual(row_duplicate_mask(frame,keep=False).tolist(),[True,True,False,False])

    def test_arrays_sets_and_literal_strings_are_not_confused(self):
        frame=pd.DataFrame({"id":[1]*4,"payload":[{"a":[1,2]},{"a":[1,2]},'{"a":[1,2]}',{"a":[2,1]}]})
        self.assertEqual(row_duplicate_mask(frame).tolist(),[False,True,False,False])
        arrays=pd.DataFrame({"value":[np.array([1,2]),np.array([1,2]),np.array([2,1])]})
        self.assertEqual(row_duplicate_mask(arrays).tolist(),[False,True,False])
        sets=pd.DataFrame({"value":[{1,2},{2,1},{1,3}]})
        self.assertEqual(row_duplicate_mask(sets).tolist(),[False,True,False])

    def test_subset_cleanup_supports_structured_fields_and_keeps_geometry(self):
        frame=gpd.GeoDataFrame({"event_id":["a","b"],"payload":[{"a":[1]},{"a":[1]}]},geometry=[Point(1,1)]*2,crs=4326)
        result=apply_row_cleanup(frame,drop_duplicates=["payload"])
        self.assertEqual(len(result),1)
        self.assertIsInstance(result,gpd.GeoDataFrame)
        self.assertEqual(result.crs,frame.crs)
        self.assertIsInstance(result.payload.iloc[0],dict)

    def source(self):
        return gpd.GeoDataFrame({"event_id":[123,123],"event_date":["31-12-2024 24:00","01-01-2025 00:00"],
            "event_type":["Sewer Issues"]*2,"point":[{"coordinates":[1,1],"type":"Point"},{"type":"Point","coordinates":[1,1]}]},
            geometry=[Point(1,1)]*2,crs=3857)

    def config(self):
        return {"schema":"risk_events","source_city":"test","source_dataset":"events","date_columns":["event_date"],
                "date_formats":{"event_date":"%d-%m-%Y %H:%M"},"geometry":{"type":"existing_geometry","crs":"EPSG:3857"}}

    def test_midnight_dedup_and_timestamp_audit_handle_nested_source_attributes(self):
        frame=self.source()
        report={}
        result=normalize_dataset(frame,self.config(),report)
        self.assertEqual(len(result),1)
        self.assertEqual(report["removed_equivalent_midnight_rows"],1)
        self.assertEqual(report["timestamp_audit"]["exact_duplicate_rows"],0)
        self.assertIsInstance(result.point.iloc[0],dict)
        self.assertEqual(audit_event_timestamps(pd.concat([result,result]))["exact_duplicate_rows"],1)
        self.assertEqual(frame.event_date.iloc[0],"31-12-2024 24:00")

    def test_conflicting_nested_attributes_are_retained(self):
        frame=self.source()
        frame.at[1,"point"]={"coordinates":[2,1],"type":"Point"}
        report={}
        result=normalize_dataset(frame,self.config(),report)
        self.assertEqual(len(result),2)
        self.assertEqual(report["midnight_identity_conflict_groups"],1)

    def test_exact_cleanup_counts_structured_duplicates(self):
        frame=self.source()
        frame.event_date="01-01-2025 00:00"
        config=self.config()
        config["drop_exact_duplicates"]=True
        report={}
        result=normalize_dataset(frame,config,report)
        self.assertEqual(len(result),1)
        self.assertEqual(report["exact_duplicate_rows"],1)
        self.assertEqual(report["removed_exact_duplicates"],1)
