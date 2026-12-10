"""Real HTTP and SQLite contract, negative, concurrency, and protocol tests for HoldIt API."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
import threading
import unittest
import zipfile
import httpx

from api.server import create_app_server

PROTOCOL_OUT = Path(__file__).resolve().parent.parent / "docs" / "testing" / "api_protocol.json"


class HoldItApiTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls._db_path = Path(cls._tmpdir.name) / "test_holdit.db"
        cls.server = create_app_server("127.0.0.1", 0, cls._db_path)
        cls.port = cls.server.server_address[1]
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls._thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls._thread.start()
        cls.protocol_log: list[dict] = []

    @classmethod
    def tearDownClass(cls) -> None:
        PROTOCOL_OUT.parent.mkdir(parents=True, exist_ok=True)
        PROTOCOL_OUT.write_text(json.dumps(cls.protocol_log, ensure_ascii=False, indent=2), encoding="utf-8")
        cls.server.shutdown()
        cls.server.server_close()
        cls._tmpdir.cleanup()

    def _record(self, test_id: str, method: str, path: str, req_body: dict | None, res: httpx.Response) -> None:
        try:
            body = res.json()
        except Exception:
            body = res.text[:200]
        self.protocol_log.append({
            "test_id": test_id,
            "method": method,
            "path": path,
            "request": req_body,
            "status_code": res.status_code,
            "response": body,
        })

    def test_01_health_and_openapi(self) -> None:
        r_health = httpx.get(f"{self.base_url}/api/health", timeout=5.0)
        self.assertEqual(r_health.status_code, 200)
        self.assertEqual(r_health.json()["status"], "ok")
        self._record("API-01", "GET", "/api/health", None, r_health)

        r_spec = httpx.get(f"{self.base_url}/openapi.json", timeout=5.0)
        self.assertEqual(r_spec.status_code, 200)
        spec = r_spec.json()
        self.assertIn("/api/articles", spec["paths"])
        self.assertIn("components", spec)
        self.assertIn("requestBody", spec["paths"]["/api/articles/{id}"]["patch"])
        self.assertIn("422", spec["paths"]["/api/articles/{id}/highlights"]["post"]["responses"])

    def test_02_create_clean_search_highlight_and_delete(self) -> None:
        noisy_html = (
            "<html><head><title>Offline First Architecture</title></head>"
            "<body><nav>Menu</nav><div class='ad-banner'>Buy now</div>"
            "<form><input type='text' value='noise'><button>Subscribe</button></form>"
            "<div class='subscribe-box'>Join newsletter</div>"
            "<article><div class='header card reading'>"
            "<p>IndexedDB stores cleaned articles locally.</p>"
            "</div><script>alert('xss')</script></article></body></html>"
        )
        payload = {
            "client_id": "test-cli-001",
            "url": "https://example.org/offline-first",
            "content_type": "article",
            "tags": ["offline", "indexeddb"],
            "raw_html": noisy_html,
        }
        r_create = httpx.post(f"{self.base_url}/api/articles", json=payload, timeout=5.0)
        self.assertEqual(r_create.status_code, 201)
        art = r_create.json()
        self.assertEqual(art["title"], "Offline First Architecture")
        self.assertIn("IndexedDB stores cleaned articles locally.", art["cleaned_text"])
        self.assertNotIn("Buy now", art["cleaned_text"])
        self.assertNotIn("Join newsletter", art["cleaned_text"])
        self.assertNotIn("Subscribe", art["cleaned_text"])
        self.assertNotIn("alert('xss')", art["cleaned_text"])
        self._record("API-02", "POST", "/api/articles", payload, r_create)

        # Idempotent retry with same client_id must not duplicate
        r_dup = httpx.post(f"{self.base_url}/api/articles", json=payload, timeout=5.0)
        self.assertEqual(r_dup.status_code, 200)
        self.assertEqual(r_dup.json()["id"], art["id"])

        # Add highlight (client_id is mandatory for idempotent writes, QA-DEF-03)
        hl_payload = {
            "quote": "IndexedDB stores cleaned articles locally.",
            "note": "Ключевой тезис",
            "color": "coral",
            "client_id": "hl-api-03",
        }
        r_hl = httpx.post(f"{self.base_url}/api/articles/{art['id']}/highlights", json=hl_payload, timeout=5.0)
        self.assertEqual(r_hl.status_code, 201)
        self._record("API-03", "POST", f"/api/articles/{art['id']}/highlights", hl_payload, r_hl)

        # Repeated request with the same client_id must return the stored highlight
        r_hl_retry = httpx.post(f"{self.base_url}/api/articles/{art['id']}/highlights", json=hl_payload, timeout=5.0)
        self.assertEqual(r_hl_retry.status_code, 200)
        self.assertEqual(r_hl_retry.json()["id"], r_hl.json()["id"])

        # Search by highlight note and tag
        r_search = httpx.get(f"{self.base_url}/api/articles", params={"q": "Ключевой"}, timeout=5.0)
        self.assertEqual(r_search.status_code, 200)
        self.assertEqual(r_search.json()["total"], 1)
        self._record("API-04", "GET", "/api/articles?q=Ключевой", None, r_search)

        # Patch title & archive
        r_patch = httpx.patch(f"{self.base_url}/api/articles/{art['id']}", json={"is_archived": True}, timeout=5.0)
        self.assertEqual(r_patch.status_code, 200)
        self.assertTrue(r_patch.json()["is_archived"])
        self._record("API-07", "PATCH", f"/api/articles/{art['id']}", {"is_archived": True}, r_patch)

        # Delete
        r_del = httpx.delete(f"{self.base_url}/api/articles/{art['id']}", timeout=5.0)
        self.assertEqual(r_del.status_code, 200)
        self._record("API-08", "DELETE", f"/api/articles/{art['id']}", None, r_del)
        r_gone = httpx.get(f"{self.base_url}/api/articles/{art['id']}", timeout=5.0)
        self.assertEqual(r_gone.status_code, 404)

    def test_03_negative_validation_and_404(self) -> None:
        bad_url = {"url": "javascript:alert(1)", "title": "Bad", "content": "text"}
        r_bad = httpx.post(f"{self.base_url}/api/articles", json=bad_url, timeout=5.0)
        self.assertEqual(r_bad.status_code, 422)
        self._record("API-05", "POST", "/api/articles", bad_url, r_bad)

        r_empty = httpx.post(
            f"{self.base_url}/api/articles",
            json={"url": "https://example.org", "title": "Empty", "raw_html": "<script>x()</script>"},
            timeout=5.0,
        )
        self.assertEqual(r_empty.status_code, 422)

        r_missing = httpx.get(f"{self.base_url}/api/articles/999999", timeout=5.0)
        self.assertEqual(r_missing.status_code, 404)
        self._record("API-06", "GET", "/api/articles/999999", None, r_missing)

        # Negative cases for PATCH, DELETE, and POST highlights
        r_patch_404 = httpx.patch(f"{self.base_url}/api/articles/999999", json={"title": "X"}, timeout=5.0)
        self.assertEqual(r_patch_404.status_code, 404)

        r_patch_400 = httpx.patch(
            f"{self.base_url}/api/articles/999999",
            content=b"{bad json",
            headers={"Content-Type": "application/json"},
            timeout=5.0,
        )
        self.assertEqual(r_patch_400.status_code, 400)
        self._record("API-09", "PATCH", "/api/articles/999999", {"raw_body": "{bad json"}, r_patch_400)

        r_del_404 = httpx.delete(f"{self.base_url}/api/articles/999999", timeout=5.0)
        self.assertEqual(r_del_404.status_code, 404)

        r_hl_404 = httpx.post(
            f"{self.base_url}/api/articles/999999/highlights",
            json={"quote": "Quote", "client_id": "hl-missing-article"},
            timeout=5.0,
        )
        self.assertEqual(r_hl_404.status_code, 404)

        r_hl_no_cid = httpx.post(
            f"{self.base_url}/api/articles/999999/highlights",
            json={"quote": "Quote"},
            timeout=5.0,
        )
        self.assertEqual(r_hl_no_cid.status_code, 422)
        self.assertIn("client_id", r_hl_no_cid.json()["detail"])

        r_tmp = httpx.post(
            f"{self.base_url}/api/articles",
            json={"url": "https://example.org/neg-check", "title": "Neg", "content": "Valid body."},
            timeout=5.0,
        )
        self.assertEqual(r_tmp.status_code, 201)
        tmp_id = r_tmp.json()["id"]

        r_patch_empty = httpx.patch(f"{self.base_url}/api/articles/{tmp_id}", json={"title": "   "}, timeout=5.0)
        self.assertEqual(r_patch_empty.status_code, 422)

        r_patch_bool = httpx.patch(f"{self.base_url}/api/articles/{tmp_id}", json={"is_archived": "yes"}, timeout=5.0)
        self.assertEqual(r_patch_bool.status_code, 422)

        r_hl_empty = httpx.post(f"{self.base_url}/api/articles/{tmp_id}/highlights", json={"quote": ""}, timeout=5.0)
        self.assertEqual(r_hl_empty.status_code, 422)

        r_hl_color = httpx.post(
            f"{self.base_url}/api/articles/{tmp_id}/highlights",
            json={"quote": "Valid quote", "color": "blue"},
            timeout=5.0,
        )
        self.assertEqual(r_hl_color.status_code, 422)

        r_cleanup = httpx.delete(f"{self.base_url}/api/articles/{tmp_id}", timeout=5.0)
        self.assertEqual(r_cleanup.status_code, 200)

    def test_04_concurrent_idempotent_writes(self) -> None:
        def post_one(idx: int) -> int:
            res = httpx.post(
                f"{self.base_url}/api/articles",
                json={
                    "client_id": "concurrent-shared-id",
                    "url": "https://example.org/concurrent",
                    "title": f"Concurrent {idx}",
                    "content": "Parallel write consistency check.",
                },
                timeout=5.0,
            )
            return res.status_code

        with ThreadPoolExecutor(max_workers=6) as pool:
            statuses = list(pool.map(post_one, range(6)))

        self.assertEqual(statuses.count(201), 1)
        self.assertEqual(statuses.count(200), 5)


if __name__ == "__main__":
    unittest.main()
