"""Fresh-start contract integration with native estimators and isolated toy sources."""
from __future__ import annotations
import contextlib
import io
import tempfile
import unittest
from pathlib import Path
import geopandas as gpd
import pandas as pd
import yaml
from shapely.geometry import box
from threadpoolctl import threadpool_limits
from urbaneventkit.pipeline_config import load_city_config, get_pipeline_path
from urbaneventkit.manifests import output_paths, manifest_valid
from urbaneventkit.workflows import run_workflow_step
from urbaneventkit.status import inspect_city_config
from urbaneventkit_runner.dashboard import create_app


class FreshMonthlyContractTests(unittest.TestCase):
    def test_native_pipeline_from_empty_outputs_for_both_feature_profiles(self):
        for city, assets in (("events_only", False), ("with_assets", True)):
            with self.subTest(city=city), tempfile.TemporaryDirectory() as directory:
                root=Path(directory)
                config_dir=root/"config/cities"/city
                config_dir.mkdir(parents=True)
                boundary=gpd.GeoDataFrame(geometry=[box(0,0,20,20)],crs=3857)
                boundary.to_file(root/"boundary.gpkg",layer="boundary",driver="GPKG")
                records=[]
                for month in pd.date_range("2020-01-01","2025-05-01",freq="MS"):
                    for x,y,count in ((5,5,4),(15,5,2),(5,15,1)):
                        for number in range(count):
                            records.append({"event_id":str(len(records)),"event_date":month+pd.Timedelta(days=14,hours=number),
                                            "event_type":"test_incident","x":x,"y":y})
                pd.DataFrame(records).to_csv(root/"events.csv",index=False)
                geometry={"type":"coordinate_columns","longitude_column":"x","latitude_column":"y","crs":"EPSG:3857"}
                datasets={"events":{"local_path":"events.csv","format":"csv","schema":"events",
                          "source_city":city,"source_dataset":"test_events","date_columns":["event_date"],"geometry":geometry}}
                roles={"events":"events"}
                if assets:
                    pd.DataFrame({"asset_id":["1","2","3"],"asset_type":["test_asset"]*3,"x":[5,15,5],"y":[5,5,15]}).to_csv(root/"assets.csv",index=False)
                    datasets["assets"]={"local_path":"assets.csv","format":"csv","schema":"asset_points",
                           "source_city":city,"source_dataset":"test_assets","geometry":geometry}
                    roles["assets"]="assets"
                raw={"city":city,"default_crs":"EPSG:3857","analysis_crs":"EPSG:3857",
                     "boundary":{"local_path":"boundary.gpkg","format":"gpkg","layer":"boundary","schema":"boundary",
                                 "geometry":{"type":"existing_geometry","crs":"EPSG:3857"}},"datasets":datasets,
                     "pipeline":{"feature_profile":"events_and_assets" if assets else "event_only","dataset_roles":roles,"cell_size":10,
                         "temporal_baseline_backtest":{"cutoff_start":"2023-09-30","cutoff_end":"2023-09-30","horizons_months":[3]},
                         "supervised_cutoffs":["2022-12-31","2023-12-31"],"future_window_months":3,
                         "monthly_supervised_start":"2022-01-31","monthly_supervised_end":"2024-12-31",
                         "monthly_future_window_months":3,"monthly_train_end":"2023-12-31","monthly_test_year":2024}}
                if assets:
                    raw["pipeline"]["feature_sources"] = {
                        "infrastructure": {"type": "point_assets", "dataset": "assets"}}
                path=config_dir/"datasets.yaml"
                path.write_text(yaml.safe_dump(raw),encoding="utf-8")
                self.assertFalse((root/"outputs").exists())
                steps=["download","intermediate","grid","baseline","supervised","monthly","monthly_evaluation"]
                if assets:
                    steps.append("ablation")
                # Native configured estimators; only thread limits are bounded for tiny fixtures.
                with threadpool_limits(limits=1),contextlib.redirect_stdout(io.StringIO()):
                    for step in steps:
                        run_workflow_step(step,path)
                config=load_city_config(path)
                summaries=[get_pipeline_path(config,f"monthly_temporal_holdout_{kind}_metrics_csv")
                           for kind in ("classification","regression")]
                if assets:
                    summaries.extend(p for p in output_paths(config,"ablation") if p.suffix == ".csv" and not p.stem.endswith("_by_cutoff"))
                for summary_path in summaries:
                    table=pd.read_csv(summary_path)
                    self.assertFalse(any(column.startswith(("top_","legacy_")) for column in table),summary_path)
                    self.assertFalse(any(column.startswith("primary_top_10") for column in table),summary_path)
                    self.assertTrue(table.primary_top_k_scope.eq("monthly_equal_weight_mean").all())
                    self.assertTrue(table.global_top_k_scope.eq("global_cell_cutoff_pool").all())
                    self.assertIn("monthly_mean_top_10_capture_rate",table)
                    self.assertIn("monthly_weighted_top_10_capture_rate",table)
                    self.assertIn("global_top_10_capture_rate",table)
                    self.assertLess(table.columns.get_loc("monthly_mean_top_10_capture_rate"),table.columns.get_loc("global_top_10_capture_rate"))
                    detail=pd.read_csv(summary_path.with_name(summary_path.stem+"_by_cutoff.csv"))
                    self.assertEqual(detail.cutoff_date.nunique(),12)
                    group=["model","top_fraction"]+(["experiment"] if "experiment" in detail else [])
                    means=detail.groupby(group).capture_rate.mean()
                    for _,row in table.iterrows():
                        key=(row.model,.1,row.experiment) if "experiment" in table else (row.model,.1)
                        self.assertAlmostEqual(row.monthly_mean_top_10_capture_rate,means.loc[key])
                self.assertTrue(all(manifest_valid(config,step) for step in steps))
                states={s["key"]:s["state"] for s in inspect_city_config(path)["stages"]}
                self.assertTrue(all(states[step]=="ready" for step in steps),states)
                app=create_app(project_root=root)
                response=app.test_client().get(f"/cities/{city}")
                self.assertEqual(response.status_code,200)
                self.assertIn(b"monthly_mean_top_",response.data)
                self.assertNotIn(b"legacy <code>top_",response.data)
