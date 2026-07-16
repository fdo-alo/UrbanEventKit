from __future__ import annotations

import argparse
from pathlib import Path

from urbanriskkit.pipeline_config import get_city_config_path
from urbanriskkit.pipelines.core import (
    run_core_pipeline,
)


DEFAULT_CITY = "san_francisco"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run UrbanRiskKit pipelines for a configured city.",
    )
    parser.add_argument(
        "--city",
        default=DEFAULT_CITY,
        help="City slug under config/cities. Ignored when --config is provided.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        help="Path to a city datasets.yaml file.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Redownload raw datasets even when local files exist.",
    )
    parser.add_argument(
        "--experiments",
        action="store_true",
        help="Run optional monthly weather/auxiliary ablation experiments.",
    )

    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    config_path = args.config or get_city_config_path(args.city)

    run_core_pipeline(config_path, overwrite=args.overwrite)

    if args.experiments:
        from urbanriskkit.experimental.ablation import (
            run_monthly_ablation_evaluation,
        )
        from urbanriskkit.experimental.pipeline_runs import (
            run_build_monthly_weather_supervised_table,
        )

        run_build_monthly_weather_supervised_table(config_path)
        run_monthly_ablation_evaluation(config_path)
