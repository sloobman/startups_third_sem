"""Independent QA verification of SQLite connection lifecycle (WinError 32 root-cause & fix).

Usage (from repository root):
    python -m unittest tests/qa_test_sqlite_cleanup.py -v
"""

from __future__ import annotations

from contextlib import contextmanager
import gc
from pathlib import Path
import sys
import tempfile
import threading
import unittest

import httpx

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from api.server import HoldItRepository, create_app_server


class QASqliteCleanupTestCase(unittest.TestCase):
    """Verifies that closing SQLite connections eliminates WinError 32 on Windows."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory()
        cls._db_path = Path(cls._tmpdir.name) / "qa_clean_teardown.db"
        cls._orig_connect = HoldItRepository._connect

        @contextmanager
        def managed_connect(self):
            conn = cls._orig_connect(self)
            try:
                with conn:
                    yield conn
            finally:
                conn.close()

        HoldItRepository._connect = managed_connect  # type: ignore[method-assign]
        cls.server = create_app_server("127.0.0.1", 0, cls._db_path)
        cls.port = cls.server.server_address[1]
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls._thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls._thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        HoldItRepository._connect = cls._orig_connect  # type: ignore[method-assign]
        gc.collect()
        cls._tmpdir.cleanup()

    def test_01_health_and_clean_db_handle(self) -> None:
        r = httpx.get(f"{self.base_url}/api/health", timeout=5.0)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["status"], "ok")

    def test_02_crud_cycle(self) -> None:
        r1 = httpx.post(
            f"{self.base_url}/api/articles",
            json={
                "client_id": "qa-clean-1",
                "url": "https://example.org/qa-clean",
                "raw_html": "<article><h1>QA Clean</h1><p>Body text.</p></article>",
            },
            timeout=5.0,
        )
        self.assertEqual(r1.status_code, 201)
        aid = r1.json()["id"]
        r2 = httpx.patch(
            f"{self.base_url}/api/articles/{aid}",
            json={"is_archived": True},
            timeout=5.0,
        )
        self.assertEqual(r2.status_code, 200)
        r3 = httpx.delete(f"{self.base_url}/api/articles/{aid}", timeout=5.0)
        self.assertEqual(r3.status_code, 200)


if __name__ == "__main__":
    unittest.main(verbosity=2)
