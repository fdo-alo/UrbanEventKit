from __future__ import annotations

import unittest
from copy import deepcopy

import pandas as pd

from urbanriskkit.cleaning import normalize_dataset
from urbanriskkit.pipeline_config import (
    get_dataset_name,
    get_dataset_names,
    load_city_config,
)
from urbanriskkit.validation import (
    validate_city_config,
    validate_dataset,
    validate_source_config,
)


class SchemaNormalizationTests(unittest.TestCase):
    def test_csv_coordinates_and_value_map_normalize_to_asset_schema(self) -> None:
        source = pd.DataFrame(
            {
                "id_fuente": [101, 102],
                "tipo_fuente": ["coladera", "pozo"],
                "longitud": [-99.13, -99.14],
                "latitud": [19.43, 19.44],
            }
        )
        config = {
            "schema": "asset_points",
            "source_city": "cdmx",
            "source_dataset": "infraestructura_prueba",
            "column_map": {
                "id_fuente": "asset_id",
                "tipo_fuente": "asset_type",
            },
            "value_map": {
                "asset_type": {
                    "coladera": "storm_drain",
                    "pozo": "manhole",
                }
            },
            "geometry": {
                "type": "coordinate_columns",
                "longitude_column": "longitud",
                "latitude_column": "latitud",
                "crs": "EPSG:4326",
            },
        }

        normalized = normalize_dataset(source, config)
        validate_dataset(normalized, "asset_points")

        self.assertEqual(normalized.asset_type.tolist(), ["storm_drain", "manhole"])
        self.assertEqual(normalized.geometry.geom_type.tolist(), ["Point", "Point"])
        self.assertEqual(str(normalized.crs), "EPSG:4326")

    def test_san_francisco_config_matches_city_contract(self) -> None:
        config = load_city_config(
            "config/cities/san_francisco/datasets.yaml"
        )
        validate_city_config(config)

    def test_row_filters_and_cleanup_use_source_then_canonical_columns(self) -> None:
        source = pd.DataFrame(
            {
                "id_reporte": ["R-1", "R-1", "R-2", "R-3"],
                "fecha": ["2024-01-01"] * 4,
                "clasificacion": ["Drenaje", "Drenaje", "Drenaje", "Agua"],
                "reporte": ["Obstruido", "Obstruido", None, "Fuga"],
                "longitud": [-99.1] * 4,
                "latitud": [19.4] * 4,
            }
        )
        config = {
            "schema": "risk_events",
            "source_city": "mexico_city",
            "source_dataset": "reports",
            "row_filters": [{"column": "clasificacion", "equals": "Drenaje"}],
            "column_map": {
                "id_reporte": "event_id",
                "fecha": "event_date",
                "reporte": "event_type",
            },
            "drop_missing": ["event_type"],
            "drop_duplicates": ["event_id"],
            "date_columns": ["event_date"],
            "geometry": {
                "type": "coordinate_columns",
                "longitude_column": "longitud",
                "latitude_column": "latitud",
                "crs": "EPSG:4326",
            },
        }

        normalized = normalize_dataset(source, config)

        self.assertEqual(normalized.event_id.tolist(), ["R-1"])
        validate_dataset(normalized, "risk_events")

    def test_event_magnitude_preserves_unit_and_creates_normalized_value(self) -> None:
        source = pd.DataFrame(
            {
                "id": ["A", "B"],
                "date": ["2024-01-01", "2024-01-02"],
                "type": ["fire", "fire"],
                "intensity": [10, 30],
                "lon": [-99.1, -99.2],
                "lat": [19.4, 19.5],
            }
        )
        config = {
            "schema": "risk_events",
            "source_city": "test_city",
            "source_dataset": "fires",
            "column_map": {
                "id": "event_id",
                "date": "event_date",
                "type": "event_type",
                "intensity": "event_magnitude",
            },
            "constant_columns": {"event_magnitude_unit": "hectares"},
            "numeric_normalizations": {
                "event_magnitude": {
                    "method": "min_max",
                    "output_column": "event_magnitude_normalized",
                }
            },
            "geometry": {
                "type": "coordinate_columns",
                "longitude_column": "lon",
                "latitude_column": "lat",
                "crs": "EPSG:4326",
            },
        }

        normalized = normalize_dataset(source, config)
        validate_dataset(normalized, "risk_events")

        self.assertEqual(normalized.event_magnitude_unit.tolist(), ["hectares"] * 2)
        self.assertEqual(normalized.event_magnitude_normalized.tolist(), [0.0, 1.0])

    def test_city_contract_requires_explicit_core_roles(self) -> None:
        config = load_city_config(
            "config/cities/san_francisco/datasets.yaml"
        )
        config = deepcopy(config)
        del config["pipeline"]["dataset_roles"]["assets"]

        with self.assertRaisesRegex(ValueError, "dataset_roles"):
            validate_city_config(config)

    def test_explicit_null_role_does_not_use_san_francisco_fallback(self) -> None:
        config = load_city_config("config/cities/mexico_city/datasets.yaml")

        self.assertIsNone(get_dataset_name(config, "assets", required=False))
        with self.assertRaisesRegex(ValueError, "explicitly disabled"):
            get_dataset_name(config, "assets")

    def test_role_can_compose_multiple_normalized_datasets(self) -> None:
        config = load_city_config("config/cities/mexico_city/datasets.yaml")
        config = deepcopy(config)
        config["pipeline"]["dataset_roles"]["events"] = {
            "datasets": ["water_reports_historical", "water_reports_current"],
            "operation": "concat",
        }

        self.assertEqual(
            get_dataset_names(config, "events"),
            ["water_reports_historical", "water_reports_current"],
        )
        validate_city_config(config)

    def test_invalid_cell_size_is_rejected_during_config_validation(self) -> None:
        config = load_city_config("config/cities/mexico_city/datasets.yaml")
        config = deepcopy(config)
        config["pipeline"]["cell_size"] = 0

        with self.assertRaisesRegex(ValueError, "cell_size"):
            validate_city_config(config)

    def test_draft_city_sources_can_be_processed(self) -> None:
        config = load_city_config("config/cities/mexico_city/datasets.yaml")

        validate_source_config(config)


if __name__ == "__main__":
    unittest.main()
