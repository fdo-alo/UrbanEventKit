from __future__ import annotations

import io
import unittest

from urbanriskkit.dashboard import create_app


class DashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = create_app()
        cls.app.config.update(TESTING=True)
        cls.client = cls.app.test_client()

    def test_city_index_and_detail_render(self) -> None:
        index = self.client.get("/")
        detail = self.client.get("/cities/san_francisco")
        self.assertEqual(index.status_code, 200)
        self.assertIn(b"San Francisco", index.data)
        self.assertEqual(detail.status_code, 200)
        self.assertIn(b"Workflow", detail.data)
        self.assertIn(b"Copy path", detail.data)
        self.assertNotIn(b"Open Folder", detail.data)

    def test_status_api_returns_stages_and_outputs(self) -> None:
        response = self.client.get("/api/cities/san_francisco/status")
        payload = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertTrue(payload["valid"])
        self.assertTrue(payload["stages"])
        self.assertIsInstance(payload["outputs"], list)

    def test_upload_rejects_incomplete_yaml(self) -> None:
        response = self.client.post(
            "/api/cities/upload",
            data={
                "config": (io.BytesIO(b"city: incomplete\n"), "datasets.yaml"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(response.status_code, 422)
        self.assertFalse(response.get_json()["ok"])

    def test_event_only_city_enables_configured_workflows(self) -> None:
        detail = self.client.get("/cities/mexico_city")

        self.assertEqual(detail.status_code, 200)
        self.assertIn(b'value="intermediate"', detail.data)
        self.assertNotIn(b'value="intermediate" disabled', detail.data)
        self.assertNotIn(b'value="grid" disabled', detail.data)
        self.assertIn(b'value="supervised" disabled', detail.data)


if __name__ == "__main__":
    unittest.main()
