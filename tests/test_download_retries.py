"""Transient downloads retry without corrupting cached or published sources."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests

from urbaneventkit.io import download_dataset


class DownloadRetryTests(unittest.TestCase):
    def response(self, chunks):
        context = MagicMock()
        context.__enter__.return_value.iter_content.return_value = chunks
        return context

    def test_connection_resets_retry_and_publish_only_complete_response(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "boundary.json"
            path.write_bytes(b"old boundary")
            with patch("urbaneventkit.io.time.sleep") as sleep, patch("urbaneventkit.io.requests.get", side_effect=[
                requests.ConnectionError("reset"), requests.Timeout("timeout"), self.response([b"new boundary"])
            ]) as get:
                download_dataset({"local_path": str(path), "source_url": "https://example.test/boundary"}, overwrite=True)
                self.assertEqual(get.call_count, 3)
                self.assertEqual(sleep.call_count, 2)
            self.assertEqual(path.read_bytes(), b"new boundary")
            self.assertEqual(list(path.parent.glob("*.download")), [])

    def test_failed_stream_does_not_contaminate_retry(self):
        def interrupted():
            yield b"incomplete prefix"
            raise requests.ConnectionError("stream reset")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "data.csv"
            with patch("urbaneventkit.io.time.sleep"), patch("urbaneventkit.io.requests.get", side_effect=[
                self.response(interrupted()), self.response([b"complete"])
            ]):
                download_dataset({"local_path": str(path), "source_url": "https://example.test/data"})
            self.assertEqual(path.read_bytes(), b"complete")

    def test_exhausted_retries_preserve_cache_and_leave_no_partial_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "data.csv"
            path.write_bytes(b"cached")
            original = path.stat().st_mtime_ns
            with patch("urbaneventkit.io.time.sleep"), patch("urbaneventkit.io.requests.get", side_effect=requests.ConnectionError("reset")) as get:
                with self.assertRaisesRegex(requests.ConnectionError, "Existing local file retained"):
                    download_dataset({"local_path": str(path), "source_url": "https://example.test/data"}, overwrite=True)
                self.assertEqual(get.call_count, 3)
            self.assertEqual(path.read_bytes(), b"cached")
            self.assertEqual(path.stat().st_mtime_ns, original)
            self.assertEqual(list(path.parent.glob("*.download")), [])

    def test_http_errors_do_not_retry(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "missing.csv"
            response = self.response([])
            response.__enter__.return_value.raise_for_status.side_effect = requests.HTTPError("404")
            with patch("urbaneventkit.io.requests.get", return_value=response) as get, patch("urbaneventkit.io.time.sleep") as sleep:
                with self.assertRaises(requests.HTTPError):
                    download_dataset({"local_path": str(path), "source_url": "https://example.test/missing"})
                self.assertEqual(get.call_count, 1)
                sleep.assert_not_called()
            self.assertFalse(path.exists())
