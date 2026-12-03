from __future__ import annotations
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
import pandas as pd
import geopandas as gpd
from shapely.geometry import Point
from urbaneventkit.temporal import temporal_coverage
from urbaneventkit.modeling import (evaluate_classifier_predictions, evaluate_regression_predictions,
    summarize_monthly_top_k, evaluate_top_k_by_cutoff, monthly_model_ranking_report,
    evaluate_prioritization_benchmarks, monthly_evaluation_metrics)


class SeasonalCoverageTests(unittest.TestCase):
    def dates(self, overrides=None):
        dates=[]
        for period in pd.period_range("2018-01", "2025-12",freq="M"):
            count=(overrides or {}).get(str(period), 600 if period.month==7 else 5 if period.month==1 else 100)
            dates.extend([period.start_time+pd.Timedelta(days=14)]*count)
        return dates

    def test_recurring_summer_peaks_and_winter_lows_are_not_seasonal_anomalies(self):
        report=temporal_coverage(self.dates())
        flags={p["month"] for p in report["suspect_periods"]}
        self.assertNotIn("2024-07",flags)
        self.assertNotIn("2024-01",flags)
        check=next(p for p in report["anomaly_checks"] if p["month"]=="2024-07")
        self.assertEqual(check["reference_method"],"same_calendar_month_prior_years")
        self.assertEqual(check["reference_median"],600)
        self.assertTrue(all(p.endswith("-07") and p<"2024-07" for p in check["reference_months"]))

    def test_unusual_same_season_spike_is_flagged_even_with_zero_mad(self):
        report=temporal_coverage(self.dates({"2024-07":1800}))
        flag=next(p for p in report["suspect_periods"] if p["month"]=="2024-07")
        self.assertTrue(any("same calendar month" in reason for reason in flag["reasons"]))
        self.assertEqual(flag["reference_median"],600)

    def test_empty_months_and_sudden_seasonal_losses_are_retained_and_flagged(self):
        dates=self.dates({"2024-06":0,"2024-08":1})
        report=temporal_coverage(dates)
        self.assertTrue({"2024-06","2024-08"} <= {p["month"] for p in report["suspect_periods"]})
        self.assertEqual(sum(report["monthly_counts"].values()),len(dates))
        self.assertEqual(report["anomaly_detection"]["minimum_prior_same_months"],3)

    def test_short_history_does_not_use_global_median_to_flag_a_seasonal_peak(self):
        dates=[value for value in self.dates() if value.year==2018]
        report=temporal_coverage(dates)
        self.assertNotIn("2018-07",{p["month"] for p in report["suspect_periods"]})
        check=next(p for p in report["anomaly_checks"] if p["month"]=="2018-07")
        self.assertEqual(check["reference_method"],"nearby_months_low_count_only")


class MonthlyRankingTests(unittest.TestCase):
    def grid(self):
        return gpd.GeoDataFrame({"cutoff_date":pd.to_datetime(["2024-01-31"]*10+["2024-02-29"]*10),
            "grid_id":[str(i) for i in range(10)]*2,
            "priority_score_baseline":list(range(100,90,-1))+list(range(1,-9,-1)),
            "event_count":list(range(10,0,-1))*2,"event_count_1y":list(range(10,0,-1))*2,
            "future_event_count":[10,10]+[0]*8+[0,80]+[0]*8,
            "future_high_event_flag":[1,1]+[0]*8+[0,1]+[0]*8,
            "future_window_months":[3]*20,
            "future_window_end":pd.to_datetime(["2024-04-30"]*10+["2024-05-31"]*10)},geometry=[Point(0,0)]*20,crs=3857)

    def test_pooled_macro_and_weighted_capture_are_explicit_and_different(self):
        grid=self.grid()
        pooled=evaluate_classifier_predictions(grid,"priority_score_baseline")
        summary=summarize_monthly_top_k(grid,"priority_score_baseline",pooled)
        self.assertAlmostEqual(pooled["top_10_capture_rate"],0.2)
        self.assertAlmostEqual(summary["global_top_10_capture_rate"],0.2)
        self.assertAlmostEqual(summary["monthly_mean_top_10_capture_rate"],0.25)
        self.assertAlmostEqual(summary["monthly_weighted_top_10_capture_rate"],0.1)
        self.assertEqual(summary["evaluation_cutoff_count"],2)
        benchmark=evaluate_prioritization_benchmarks(grid)
        rate=benchmark.loc[benchmark.method.eq("heuristic_baseline") & benchmark.top_fraction.eq(.1),"capture_rate"].mean()
        self.assertAlmostEqual(rate,summary["monthly_mean_top_10_capture_rate"])

    def test_monthly_contract_has_only_explicit_scopes_and_primary_columns_first(self):
        from urbaneventkit.modeling import order_monthly_metric_columns
        grid=self.grid()
        pooled=evaluate_classifier_predictions(grid,"priority_score_baseline")
        monthly=monthly_evaluation_metrics(grid,"priority_score_baseline",pooled)
        self.assertFalse(any(key.startswith(("top_", "legacy_", "primary_top_10")) for key in monthly))
        self.assertEqual(monthly["global_top_10_capture_rate"],pooled["top_10_capture_rate"])
        self.assertEqual(monthly["primary_top_k_scope"],"monthly_equal_weight_mean")
        self.assertAlmostEqual(monthly["monthly_mean_top_10_capture_rate"],0.25)
        ordered=order_monthly_metric_columns(pd.DataFrame([{**monthly,"model":"heuristic_baseline"}]))
        self.assertLess(ordered.columns.get_loc("monthly_mean_top_10_capture_rate"),ordered.columns.get_loc("global_top_10_capture_rate"))

    def test_per_cutoff_report_preserves_budget_and_forecast_dates(self):
        detail=evaluate_top_k_by_cutoff(self.grid(),"priority_score_baseline")
        self.assertEqual(len(detail),8)
        self.assertTrue(detail.loc[detail.top_fraction.eq(.1),"top_n_cells"].eq(1).all())
        self.assertEqual(set(detail.ranking_scope),{"separate_top_k_per_cutoff"})
        self.assertTrue(detail.future_window_months.eq(3).all())
        self.assertEqual(detail.loc[detail.cutoff_date.eq(pd.Timestamp("2024-02-29")),"future_window_end"].iloc[0],pd.Timestamp("2024-05-31"))

    def test_zero_target_month_and_one_class_do_not_break_reports(self):
        grid=self.grid()
        grid.loc[grid.cutoff_date.eq(pd.Timestamp("2024-02-29")),"future_event_count"]=0
        grid["future_high_event_flag"]=0
        metrics=evaluate_classifier_predictions(grid,"priority_score_baseline")
        self.assertTrue(np.isnan(metrics["roc_auc"]))
        summary=summarize_monthly_top_k(grid,"priority_score_baseline",metrics)
        self.assertEqual(summary["zero_target_cutoff_count"],1)
        self.assertAlmostEqual(summary["monthly_mean_top_10_capture_rate"],0.25)

    def test_each_model_has_its_own_per_cutoff_rows(self):
        grid=self.grid()
        grid["logistic_regression_monthly_score"]=-grid.priority_score_baseline
        report=monthly_model_ranking_report(grid,pd.DataFrame({"model":["heuristic_baseline","logistic_regression"]}))
        self.assertEqual(len(report),16)
        self.assertEqual(report.groupby("model").cutoff_date.nunique().tolist(),[2,2])

    def test_pipeline_saves_and_discovers_detail_next_to_custom_summary_paths(self):
        from urbaneventkit.experimental import pipeline_runs
        from city_fixtures import city_config
        from urbaneventkit.manifests import output_paths
        from urbaneventkit.status import discover_artifacts
        with tempfile.TemporaryDirectory() as directory:
            config=city_config("with_assets")
            config["_project_root"]=directory
            config["pipeline"].update(monthly_train_end="2023-12-31",monthly_test_year=2024,
                monthly_temporal_holdout_classification_metrics_csv="custom/classification.csv",
                monthly_temporal_holdout_regression_metrics_csv="custom/regression.csv")
            grid=self.grid()
            classifier=pd.DataFrame([{**monthly_evaluation_metrics(grid,"priority_score_baseline",evaluate_classifier_predictions(grid,"priority_score_baseline")),"model":"heuristic_baseline"}])
            regressor=pd.DataFrame([{**monthly_evaluation_metrics(grid,"priority_score_baseline",evaluate_regression_predictions(grid,"priority_score_baseline")),"model":"heuristic_baseline"}])
            with patch("urbaneventkit.experimental.source_features.read_registry",return_value={"event_count":{"sources":[]}}), patch.object(pipeline_runs,"load_city_config",return_value=config), patch.object(pipeline_runs.gpd,"read_file",return_value=grid), \
                 patch.object(pipeline_runs,"run_monthly_temporal_holdout_classification",return_value=(grid,classifier)), \
                 patch.object(pipeline_runs,"run_monthly_temporal_holdout_count_regression",return_value=(grid,regressor)):
                pipeline_runs.run_monthly_temporal_holdout_evaluation("unused.yaml")
            detailed=Path(directory)/"custom/classification_by_cutoff.csv"
            self.assertTrue(detailed.is_file())
            self.assertEqual(len(pd.read_csv(detailed)),8)
            self.assertIn(detailed,output_paths(config,"monthly_evaluation"))
            self.assertIn(str(detailed),{a["path"] for a in discover_artifacts(config)})


    def test_ablation_exports_per_cutoff_results_for_each_experiment(self):
        from urbaneventkit.experimental import ablation
        from city_fixtures import city_config
        from urbaneventkit.manifests import output_paths
        import contextlib,io
        with tempfile.TemporaryDirectory() as directory:
            config=city_config("with_assets")
            config["_project_root"]=directory
            config["pipeline"].update(monthly_train_end="2023-12-31",monthly_test_year=2024)
            grid=self.grid()
            classifier=evaluate_classifier_predictions(grid,"priority_score_baseline")
            regressor=evaluate_regression_predictions(grid,"priority_score_baseline")
            classifier=monthly_evaluation_metrics(grid,"priority_score_baseline",classifier)
            regressor=monthly_evaluation_metrics(grid,"priority_score_baseline",regressor)
            for metrics in (classifier,regressor):
                metrics["model"]="heuristic_baseline"
            def classification(**kwargs):
                return grid.copy(),pd.DataFrame([classifier])
            def regression(**kwargs):
                return grid.copy(),pd.DataFrame([regressor])
            with patch.object(ablation,"load_city_config",return_value=config), patch.object(ablation.gpd,"read_file",return_value=grid), \
                 patch("urbaneventkit.experimental.source_features.read_registry",return_value={"event_count":{"sources":[]},"asset_count":{"sources":["inventory"]}}), \
                 patch.object(ablation,"run_monthly_temporal_holdout_classification",side_effect=classification), \
                 patch.object(ablation,"run_monthly_temporal_holdout_count_regression",side_effect=regression), contextlib.redirect_stdout(io.StringIO()):
                ablation.run_monthly_ablation_evaluation("unused.yaml")
            paths=output_paths(config,"ablation")
            self.assertEqual(len(paths),5)
            self.assertTrue(all(path.is_file() for path in paths))
            for path in paths:
                if path.stem.endswith("by_cutoff"):
                    detail=pd.read_csv(path)
                    self.assertEqual(set(detail.experiment),{"target_only","add_inventory"})
                    self.assertEqual(len(detail),16)
