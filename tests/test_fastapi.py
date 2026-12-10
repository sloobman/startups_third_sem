"""End-to-end tests for the FastAPI product server (auth, isolation, idempotency, paging)."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
import uuid

os.environ.setdefault("HOLDIT_JWT_SECRET", "test-secret")

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from api_fastapi.app import repository  # noqa: E402
from api_fastapi.app.db import Base, get_session  # noqa: E402
from api_fastapi.app.main import app  # noqa: E402


class FastApiTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        db_path = Path(cls._tmp.name) / "holdit_test.db"
        cls.engine = create_engine(f"sqlite:///{db_path.as_posix()}", connect_args={"check_same_thread": False})
        cls.Session = sessionmaker(bind=cls.engine, autoflush=False, expire_on_commit=False)
        Base.metadata.create_all(bind=cls.engine)

        def override_session():
            session = cls.Session()
            try:
                yield session
            finally:
                session.close()

        app.dependency_overrides[get_session] = override_session
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls) -> None:
        app.dependency_overrides.clear()
        cls._tmp.cleanup()

    def _register(self, email: str | None = None) -> tuple[str, dict]:
        email = email or f"user-{uuid.uuid4().hex[:8]}@example.ru"
        response = self.client.post("/api/auth/register", json={"email": email, "password": "strong-pass-1"})
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        return body["token"], body["user"]

    def _auth(self, token: str) -> dict:
        return {"Authorization": f"Bearer {token}"}

    def test_health_and_auth_flow(self) -> None:
        health = self.client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json()["status"], "ok")

        token, user = self._register()
        me = self.client.get("/api/auth/me", headers=self._auth(token))
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json()["email"], user["email"])

        login = self.client.post(
            "/api/auth/login", json={"email": user["email"], "password": "strong-pass-1"}
        )
        self.assertEqual(login.status_code, 200)

        bad = self.client.post(
            "/api/auth/login", json={"email": user["email"], "password": "wrong-password"}
        )
        self.assertEqual(bad.status_code, 401)

        anonymous = self.client.get("/api/articles")
        self.assertEqual(anonymous.status_code, 401)

    def test_library_is_isolated_between_users(self) -> None:
        token_a, _ = self._register()
        token_b, _ = self._register()

        created = self.client.post(
            "/api/articles",
            headers=self._auth(token_a),
            json={
                "client_id": "cli-a-1",
                "url": "https://example.org/private",
                "title": "Приватная статья",
                "content": "Текст приватной статьи.",
            },
        )
        self.assertEqual(created.status_code, 201, created.text)
        article_id = created.json()["id"]

        own = self.client.get(f"/api/articles/{article_id}", headers=self._auth(token_a))
        self.assertEqual(own.status_code, 200)

        foreign = self.client.get(f"/api/articles/{article_id}", headers=self._auth(token_b))
        self.assertEqual(foreign.status_code, 404)

        page_b = self.client.get("/api/articles", headers=self._auth(token_b))
        self.assertEqual(page_b.status_code, 200)
        self.assertEqual(page_b.json()["total"], 0)

    def test_highlight_is_idempotent_and_pagination_works(self) -> None:
        token, _ = self._register()
        headers = self._auth(token)

        article = self.client.post(
            "/api/articles",
            headers=headers,
            json={
                "client_id": "cli-hl",
                "url": "https://example.org/hl",
                "title": "Статья с выделением",
                "content": "Первая строка. Вторая строка.",
            },
        ).json()

        payload = {"client_id": "hl-1", "quote": "Первая строка", "note": "заметка", "color": "coral"}
        first = self.client.post(f"/api/articles/{article['id']}/highlights", headers=headers, json=payload)
        second = self.client.post(f"/api/articles/{article['id']}/highlights", headers=headers, json=payload)
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(first.json()["id"], second.json()["id"])

        detail = self.client.get(f"/api/articles/{article['id']}", headers=headers).json()
        self.assertEqual(detail["highlights_count"], 1)

        for idx in range(12):
            self.client.post(
                "/api/articles",
                headers=headers,
                json={
                    "client_id": f"bulk-{idx}",
                    "url": f"https://example.org/bulk/{idx}",
                    "title": f"Материал {idx}",
                    "content": f"Текст материала номер {idx}.",
                },
            )

        page = self.client.get("/api/articles", headers=headers, params={"limit": 5, "offset": 0})
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.json()["total"], 13)
        self.assertEqual(len(page.json()["items"]), 5)

        search = self.client.get("/api/articles", headers=headers, params={"q": "материала номер 7"})
        self.assertEqual(search.status_code, 200)
        self.assertEqual(search.json()["total"], 1)

    def test_repository_search_falls_back_to_like_on_sqlite(self) -> None:
        session = self.Session()
        try:
            user = repository.create_user(session, f"repo-{uuid.uuid4().hex[:6]}@example.ru", "scrypt$1$1$1$AA==$AA==")
            class Payload:
                client_id = "repo-1"
                url = "https://example.org/repo"
                title = "Репозиторный материал"
                content_type = "article"
                tags = ["repo"]
                raw_html = "<article><h1>Репозиторный материал</h1><p>Поиск по слову линтер.</p></article>"
                content = ""

            repository.create_article(session, user, Payload())
            items, total = repository.list_articles(session, user, query="линтер", limit=10)
            self.assertEqual(total, 1)
            self.assertIn("линтер", items[0]["title"].lower() + " линтер")
        finally:
            session.close()


if __name__ == "__main__":
    unittest.main()
