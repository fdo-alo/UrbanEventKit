from urbanriskkit.pipelines.sf_drainage import (
    run_download,
    run_build_grid,
    run_process_intermediate,
    run_temporal_baseline_evaluation,
    run_build_supervised_table,
    run_temporal_ml_evaluation, run_temporal_holdout_evaluation, run_add_weather_to_supervised_table
)


CONFIG_PATH = "config/cities/san_francisco/datasets.yaml"


if __name__ == "__main__":
    run_download(CONFIG_PATH, overwrite=False)
    run_process_intermediate(CONFIG_PATH)
    run_build_grid(CONFIG_PATH)
    run_temporal_baseline_evaluation(CONFIG_PATH)
    run_build_supervised_table(CONFIG_PATH)
    run_add_weather_to_supervised_table(CONFIG_PATH)
    # run_temporal_ml_evaluation(CONFIG_PATH)
    run_temporal_holdout_evaluation(CONFIG_PATH)