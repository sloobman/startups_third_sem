"""Local HoldIt test API server and static prototype host.

Provides REST endpoints (/api/health, /api/articles, /api/articles/{id},
/api/articles/{id}/highlights), OpenAPI 3.0 spec (/openapi.json), Swagger-like
interactive UI (/docs), and serves static workspace files safely.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from html.parser import HTMLParser
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
from typing import Any, Iterator
from urllib.parse import parse_qs, unquote, urlparse

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"
DEFAULT_DB_PATH = Path(__file__).resolve().parent / "holdit.db"
ALLOWED_TYPES = {"article", "post", "pdf"}
ALLOWED_COLORS = {"coral", "amber", "mint"}


class _ArticleHTMLCleaner(HTMLParser):
    """Extracts readable text and title while stripping scripts, ads, and nav."""

    _SKIP_TAGS = {"script", "style", "noscript", "svg", "iframe", "nav", "footer", "aside", "form"}
    _SKIP_ROLES = {
        "navigation",
        "banner",
        "contentinfo",
        "complementary",
        "search",
        "menu",
        "menubar",
        "dialog",
        "alertdialog",
    }
    _VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
    _BLOCK_TAGS = {"p", "h1", "h2", "h3", "h4", "li", "blockquote", "pre", "article", "section", "div"}
    _NOISE_HINTS = (
        "ad",
        "ads",
        "banner",
        "cookie",
        "popup",
        "promo",
        "sidebar",
        "subscribe",
        "infobox",
        "navbox",
        "lang",
        "languages",
        "vector",
        "breadcrumb",
        "related",
        "share",
        "social",
        "toc",
    )

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._article_depth = 0
        self._main_depth = 0
        self._in_title = False
        self._in_h1 = False
        self._h1_captured = False
        self.title_parts: list[str] = []
        self._h1_parts: list[str] = []
        self._body_chunks: list[str] = []
        self._article_chunks: list[str] = []
        self._main_chunks: list[str] = []

    def _append_chunk(self, chunk: str) -> None:
        self._body_chunks.append(chunk)
        if self._article_depth > 0:
            self._article_chunks.append(chunk)
        if self._main_depth > 0:
            self._main_chunks.append(chunk)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        marker = f"{attr_map.get('class', '')} {attr_map.get('id', '')}".lower()
        role = attr_map.get("role", "").lower()
        is_noise = any(re.search(rf"(?:^|[-_\s]){hint}(?:$|[-_\s])", marker) for hint in self._NOISE_HINTS)
        is_role_noise = role in self._SKIP_ROLES
        aria_hidden = attr_map.get("aria-hidden", "").lower() == "true"

        if self._skip_depth > 0 or tag_l in self._SKIP_TAGS or is_noise or is_role_noise or aria_hidden:
            if tag_l not in self._VOID_TAGS:
                self._skip_depth += 1
            return
        if tag_l == "title":
            self._in_title = True
        if tag_l == "h1" and not self._h1_captured:
            self._in_h1 = True
        if tag_l == "article":
            self._article_depth += 1
        elif tag_l == "main":
            self._main_depth += 1
        if tag_l in self._BLOCK_TAGS:
            self._append_chunk("\n")

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if tag_l in self._VOID_TAGS:
            return
        if self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if tag_l == "title":
            self._in_title = False
        if tag_l == "h1" and self._in_h1:
            self._in_h1 = False
            self._h1_captured = True
        if tag_l in self._BLOCK_TAGS:
            self._append_chunk("\n")
        if tag_l == "article" and self._article_depth > 0:
            self._article_depth -= 1
        elif tag_l == "main" and self._main_depth > 0:
            self._main_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if self._in_title:
            self.title_parts.append(data)
            return
        if self._in_h1:
            self._h1_parts.append(data)
        self._append_chunk(data)

    def result(self) -> tuple[str, str]:
        h1_title = re.sub(r"\s+", " ", "".join(self._h1_parts)).strip()
        doc_title = re.sub(r"\s+", " ", "".join(self.title_parts)).strip()
        title = h1_title or doc_title

        if "".join(self._article_chunks).strip():
            chunks = self._article_chunks
        elif "".join(self._main_chunks).strip():
            chunks = self._main_chunks
        else:
            chunks = self._body_chunks

        raw_text = "".join(chunks)
        lines = [re.sub(r"[ \t]+", " ", line).strip() for line in raw_text.splitlines()]
        paragraphs: list[str] = []
        for line in lines:
            if line and (not paragraphs or paragraphs[-1] != line):
                paragraphs.append(line)
        return title, "\n\n".join(paragraphs)


def clean_html_content(raw_html: str) -> tuple[str, str]:
    """Return (extracted_title, cleaned_text) from HTML or plain text."""
    if "<" not in raw_html or ">" not in raw_html:
        lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in raw_html.splitlines()]
        return "", "\n\n".join(ln for ln in lines if ln)
    parser = _ArticleHTMLCleaner()
    parser.feed(raw_html)
    parser.close()
    return parser.result()


def utc_now_iso() -> str:
    """Return ISO-8601 UTC timestamp string."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def compute_reading_metrics(text: str) -> tuple[int, int]:
    """Return (word_count, reading_minutes) assuming 200 words/min."""
    words = len(re.findall(r"\S+", text))
    minutes = max(1, (words + 199) // 200) if words else 1
    return words, minutes


def validate_url(url: str) -> bool:
    """Verify http/https URL structure."""
    cleaned = url.strip()
    if not cleaned or re.search(r"\s", cleaned):
        return False
    parsed = urlparse(cleaned)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


class HoldItRepository:
    """SQLite persistence layer with serialized write transactions."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        """Open a connection, commit on success, roll back on error and always close it.

        sqlite3.Connection used as a context manager only commits/rolls back; it does not
        close the handle. Leaving handles open keeps the database file locked on Windows
        and breaks cleanup of temporary databases (QA-DEF-01).
        """
        conn = self._connect()
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        schema = SCHEMA_PATH.read_text(encoding="utf-8")
        with self._lock:
            with self._db() as conn:
                conn.executescript(schema)
                self._migrate_schema(conn)
                self._backfill_fts(conn)

    def _migrate_schema(self, conn: sqlite3.Connection) -> None:
        """Bring older databases up to the current schema."""
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(highlights)").fetchall()}
        if "client_id" not in columns:
            conn.execute("ALTER TABLE highlights ADD COLUMN client_id TEXT")
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_highlights_client "
            "ON highlights(article_id, client_id) WHERE client_id IS NOT NULL"
        )

    def _backfill_fts(self, conn: sqlite3.Connection) -> None:
        """Fill the full-text index for databases created before it existed."""
        indexed = conn.execute("SELECT COUNT(*) FROM articles_fts").fetchone()[0]
        if indexed:
            return
        rows = conn.execute("SELECT id, title, url, cleaned_text, tags_json FROM articles").fetchall()
        for row in rows:
            self._fts_upsert(conn, row["id"])

    def _fts_upsert(self, conn: sqlite3.Connection, article_id: int) -> None:
        """Rebuild the search row of one article including its highlights."""
        conn.execute("DELETE FROM articles_fts WHERE article_id = ?", (article_id,))
        row = conn.execute(
            "SELECT id, title, url, cleaned_text, tags_json FROM articles WHERE id = ?",
            (article_id,),
        ).fetchone()
        if not row:
            return
        notes = " ".join(
            f"{h['quote']} {h['note']}"
            for h in conn.execute(
                "SELECT quote, note FROM highlights WHERE article_id = ?", (article_id,)
            ).fetchall()
        )
        conn.execute(
            "INSERT INTO articles_fts (article_id, title, url, body, tags, notes) VALUES (?, ?, ?, ?, ?, ?)",
            (
                row["id"],
                row["title"],
                row["url"],
                row["cleaned_text"],
                " ".join(json.loads(row["tags_json"])),
                notes,
            ),
        )

    @staticmethod
    def _fts_query(raw: str) -> str:
        """Turn a user query into a safe FTS5 expression (every token is a prefix)."""
        tokens = re.findall(r"[\w\-]+", raw, flags=re.UNICODE)
        if not tokens:
            return '""'
        return " ".join(f'"{token}"*' for token in tokens)

    def _row_to_article(
        self,
        conn: sqlite3.Connection,
        row: sqlite3.Row,
        include_text: bool = True,
        include_highlights: bool = True,
    ) -> dict[str, Any]:
        if include_highlights:
            highlights = conn.execute(
                "SELECT id, article_id, client_id, quote, note, color, created_at "
                "FROM highlights WHERE article_id = ? ORDER BY id ASC",
                (row["id"],),
            ).fetchall()
            highlights_count = len(highlights)
        else:
            highlights = []
            highlights_count = row["highlights_count"] if "highlights_count" in row.keys() else 0

        data: dict[str, Any] = {
            "id": row["id"],
            "client_id": row["client_id"],
            "url": row["url"],
            "title": row["title"],
            "content_type": row["content_type"],
            "summary": row["summary"],
            "tags": json.loads(row["tags_json"]),
            "word_count": row["word_count"],
            "reading_minutes": row["reading_minutes"],
            "is_archived": bool(row["is_archived"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "highlights_count": highlights_count,
            "highlights": [dict(h) for h in highlights],
        }
        if include_text:
            data["cleaned_text"] = row["cleaned_text"]
        return data

    def health(self) -> dict[str, Any]:
        with self._db() as conn:
            count = conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
        return {"status": "ok", "db": "sqlite", "articles_count": count}

    def list_articles(
        self,
        query: str = "",
        tag: str = "",
        content_type: str = "",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        """Return one page of articles and the total number of matches.

        Filtering, search and counting are executed by SQLite. Full-text search uses the
        FTS5 index, so the previous Python-side scan of every article (QA-DEF-05) is gone.
        """
        where: list[str] = []
        params: list[Any] = []

        type_norm = content_type.strip().lower()
        if type_norm:
            where.append("a.content_type = ?")
            params.append(type_norm)

        tag_norm = tag.strip().lower()
        if tag_norm:
            where.append("a.tags_json LIKE ?")
            params.append(f'%"{tag_norm}"%')

        query_text = query.strip()
        if query_text:
            where.append("a.id IN (SELECT article_id FROM articles_fts WHERE articles_fts MATCH ?)")
            params.append(self._fts_query(query_text))

        where_sql = f" WHERE {' AND '.join(where)}" if where else ""
        limit = max(1, min(int(limit), 200))
        offset = max(0, int(offset))

        with self._db() as conn:
            total = conn.execute(f"SELECT COUNT(*) FROM articles a{where_sql}", params).fetchone()[0]
            rows = conn.execute(
                f"""
                SELECT a.*,
                       (SELECT COUNT(*) FROM highlights h WHERE h.article_id = a.id) AS highlights_count
                FROM articles a{where_sql}
                ORDER BY a.id DESC
                LIMIT ? OFFSET ?
                """,
                params + [limit, offset],
            ).fetchall()
            items = [
                self._row_to_article(conn, row, include_text=False, include_highlights=False)
                for row in rows
            ]
        return items, int(total)

    def get_article(self, article_id: int) -> dict[str, Any] | None:
        with self._db() as conn:
            row = conn.execute("SELECT * FROM articles WHERE id = ?", (article_id,)).fetchone()
            return self._row_to_article(conn, row, include_text=True) if row else None

    def create_article(self, payload: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        url = str(payload.get("url", "")).strip()
        if not validate_url(url):
            raise ValueError("Поле url должно быть корректным адресом http:// или https://.")

        raw_html = str(payload.get("raw_html") or "")
        raw_content = str(payload.get("content") or "")
        extracted_title, cleaned_from_html = clean_html_content(raw_html or raw_content)
        cleaned_text = cleaned_from_html.strip()
        if not cleaned_text:
            raise ValueError("Содержимое статьи не может быть пустым после очистки.")

        title = str(payload.get("title") or extracted_title or "").strip()
        if not title:
            raise ValueError("Поле title обязательно, если заголовок не удалось извлечь из HTML.")

        content_type = str(payload.get("content_type") or "article").strip().lower()
        if content_type not in ALLOWED_TYPES:
            raise ValueError("Недопустимый content_type; ожидается article, post или pdf.")

        raw_tags = payload.get("tags") or []
        if not isinstance(raw_tags, list) or any(not isinstance(t, str) for t in raw_tags):
            raise ValueError("Поле tags должно быть массивом строк.")
        tags = sorted({t.strip() for t in raw_tags if t.strip()})

        client_id = payload.get("client_id")
        if client_id is not None:
            client_id = str(client_id).strip() or None

        words, minutes = compute_reading_metrics(cleaned_text)
        summary = cleaned_text[:180].rstrip() + ("..." if len(cleaned_text) > 180 else "")
        now = utc_now_iso()

        with self._lock:
            with self._db() as conn:
                conn.execute("BEGIN IMMEDIATE")
                if client_id:
                    existing = conn.execute("SELECT * FROM articles WHERE client_id = ?", (client_id,)).fetchone()
                    if existing:
                        return self._row_to_article(conn, existing), False

                cur = conn.execute(
                    """
                    INSERT INTO articles (
                        client_id, url, title, content_type, cleaned_text, summary,
                        tags_json, word_count, reading_minutes, is_archived, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                    """,
                    (client_id, url, title, content_type, cleaned_text, summary,
                     json.dumps(tags, ensure_ascii=False), words, minutes, now, now),
                )
                row = conn.execute("SELECT * FROM articles WHERE id = ?", (cur.lastrowid,)).fetchone()
                self._fts_upsert(conn, cur.lastrowid)
                return self._row_to_article(conn, row), True

    def update_article(self, article_id: int, payload: dict[str, Any]) -> dict[str, Any] | None:
        with self._lock:
            with self._db() as conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("SELECT * FROM articles WHERE id = ?", (article_id,)).fetchone()
                if not row:
                    return None

                title = row["title"]
                if "title" in payload:
                    title = str(payload["title"]).strip()
                    if not title:
                        raise ValueError("Поле title не может быть пустым.")

                tags_json = row["tags_json"]
                if "tags" in payload:
                    raw_tags = payload["tags"]
                    if not isinstance(raw_tags, list) or any(not isinstance(t, str) for t in raw_tags):
                        raise ValueError("Поле tags должно быть массивом строк.")
                    tags_json = json.dumps(sorted({t.strip() for t in raw_tags if t.strip()}), ensure_ascii=False)

                is_archived = row["is_archived"]
                if "is_archived" in payload:
                    if not isinstance(payload["is_archived"], bool):
                        raise ValueError("Поле is_archived должно быть булевым значением.")
                    is_archived = int(payload["is_archived"])

                now = utc_now_iso()
                conn.execute(
                    "UPDATE articles SET title = ?, tags_json = ?, is_archived = ?, updated_at = ? WHERE id = ?",
                    (title, tags_json, is_archived, now, article_id),
                )
                updated = conn.execute("SELECT * FROM articles WHERE id = ?", (article_id,)).fetchone()
                self._fts_upsert(conn, article_id)
                return self._row_to_article(conn, updated)

    def delete_article(self, article_id: int) -> bool:
        with self._lock:
            with self._db() as conn:
                conn.execute("BEGIN IMMEDIATE")
                cur = conn.execute("DELETE FROM articles WHERE id = ?", (article_id,))
                conn.execute("DELETE FROM articles_fts WHERE article_id = ?", (article_id,))
                return cur.rowcount > 0

    def add_highlight(
        self, article_id: int, payload: dict[str, Any]
    ) -> tuple[dict[str, Any], bool] | None:
        """Insert a highlight idempotently.

        client_id is mandatory: a repeated request with the same client_id returns the
        stored highlight instead of creating a duplicate (QA-DEF-03).
        """
        quote = str(payload.get("quote") or "").strip()
        if not quote:
            raise ValueError("Поле quote не может быть пустым.")
        note = str(payload.get("note") or "").strip()
        color = str(payload.get("color") or "coral").strip().lower()
        if color not in ALLOWED_COLORS:
            raise ValueError("Недопустимый цвет выделения; ожидается coral, amber или mint.")

        client_id = payload.get("client_id")
        client_id = str(client_id).strip() if client_id is not None else ""
        if not client_id:
            raise ValueError("Поле client_id обязательно для идемпотентного сохранения выделения.")

        now = utc_now_iso()

        with self._lock:
            with self._db() as conn:
                conn.execute("BEGIN IMMEDIATE")
                article = conn.execute("SELECT id FROM articles WHERE id = ?", (article_id,)).fetchone()
                if not article:
                    return None

                existing = conn.execute(
                    "SELECT * FROM highlights WHERE article_id = ? AND client_id = ?",
                    (article_id, client_id),
                ).fetchone()
                if existing:
                    return dict(existing), False

                cur = conn.execute(
                    "INSERT INTO highlights (article_id, client_id, quote, note, color, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (article_id, client_id, quote, note, color, now),
                )
                row = conn.execute("SELECT * FROM highlights WHERE id = ?", (cur.lastrowid,)).fetchone()
                self._fts_upsert(conn, article_id)
                return dict(row), True


def build_openapi_spec() -> dict[str, Any]:
    """Return OpenAPI 3.0 specification matching the HoldIt API contract."""
    id_param = {"name": "id", "in": "path", "required": True, "schema": {"type": "integer"}}
    err_ref = {"$ref": "#/components/schemas/ErrorResponse"}
    return {
        "openapi": "3.0.3",
        "info": {
            "title": "HoldIt Local Test API",
            "version": "1.0.0",
            "description": "Локальный тестовый сервер контракта клиент-серверной синхронизации библиотеки HoldIt.",
        },
        "components": {
            "schemas": {
                "ArticleCreate": {
                    "type": "object",
                    "required": ["url"],
                    "properties": {
                        "client_id": {"type": "string", "nullable": True},
                        "url": {"type": "string", "format": "uri"},
                        "title": {"type": "string"},
                        "content_type": {"type": "string", "enum": ["article", "post", "pdf"], "default": "article"},
                        "tags": {"type": "array", "items": {"type": "string"}},
                        "raw_html": {"type": "string"},
                        "content": {"type": "string"},
                    },
                },
                "ArticleUpdate": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "tags": {"type": "array", "items": {"type": "string"}},
                        "is_archived": {"type": "boolean"},
                    },
                },
                "HighlightCreate": {
                    "type": "object",
                    "required": ["quote"],
                    "properties": {
                        "quote": {"type": "string"},
                        "note": {"type": "string"},
                        "color": {"type": "string", "enum": ["coral", "amber", "mint"], "default": "coral"},
                    },
                },
                "Highlight": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "integer"},
                        "article_id": {"type": "integer"},
                        "quote": {"type": "string"},
                        "note": {"type": "string"},
                        "color": {"type": "string"},
                        "created_at": {"type": "string", "format": "date-time"},
                    },
                },
                "Article": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "integer"},
                        "client_id": {"type": "string", "nullable": True},
                        "url": {"type": "string"},
                        "title": {"type": "string"},
                        "content_type": {"type": "string"},
                        "summary": {"type": "string"},
                        "tags": {"type": "array", "items": {"type": "string"}},
                        "word_count": {"type": "integer"},
                        "reading_minutes": {"type": "integer"},
                        "is_archived": {"type": "boolean"},
                        "created_at": {"type": "string", "format": "date-time"},
                        "updated_at": {"type": "string", "format": "date-time"},
                        "highlights_count": {"type": "integer"},
                        "highlights": {"type": "array", "items": {"$ref": "#/components/schemas/Highlight"}},
                        "cleaned_text": {"type": "string"},
                    },
                },
                "ErrorResponse": {
                    "type": "object",
                    "properties": {"detail": {"type": "string"}},
                },
            }
        },
        "paths": {
            "/api/health": {"get": {"summary": "Проверка состояния сервера и SQLite", "responses": {"200": {"description": "OK"}}}},
            "/api/articles": {
                "get": {
                    "summary": "Список сохранённых материалов с поиском по q, tag и type",
                    "parameters": [
                        {"name": "q", "in": "query", "schema": {"type": "string"}},
                        {"name": "tag", "in": "query", "schema": {"type": "string"}},
                        {"name": "type", "in": "query", "schema": {"type": "string"}},
                    ],
                    "responses": {"200": {"description": "Список статей"}},
                },
                "post": {
                    "summary": "Сохранение и серверная очистка веб-страницы",
                    "requestBody": {
                        "required": True,
                        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/ArticleCreate"}}},
                    },
                    "responses": {
                        "200": {"description": "Идемпотентный возврат существующей записи", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Article"}}}},
                        "201": {"description": "Создано", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Article"}}}},
                        "400": {"description": "Некорректный JSON", "content": {"application/json": {"schema": err_ref}}},
                        "422": {"description": "Ошибка валидации", "content": {"application/json": {"schema": err_ref}}},
                    },
                },
            },
            "/api/articles/{id}": {
                "get": {
                    "summary": "Получение материала по ID",
                    "parameters": [id_param],
                    "responses": {
                        "200": {"description": "OK", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Article"}}}},
                        "404": {"description": "Не найдено", "content": {"application/json": {"schema": err_ref}}},
                    },
                },
                "patch": {
                    "summary": "Обновление заголовка, тегов или статуса архива",
                    "parameters": [id_param],
                    "requestBody": {
                        "required": True,
                        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/ArticleUpdate"}}},
                    },
                    "responses": {
                        "200": {"description": "Обновлено", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Article"}}}},
                        "400": {"description": "Некорректный JSON", "content": {"application/json": {"schema": err_ref}}},
                        "404": {"description": "Не найдено", "content": {"application/json": {"schema": err_ref}}},
                        "422": {"description": "Ошибка валидации", "content": {"application/json": {"schema": err_ref}}},
                    },
                },
                "delete": {
                    "summary": "Удаление материала и связанных выделений",
                    "parameters": [id_param],
                    "responses": {
                        "200": {"description": "Удалено"},
                        "404": {"description": "Не найдено", "content": {"application/json": {"schema": err_ref}}},
                    },
                },
            },
            "/api/articles/{id}/highlights": {
                "post": {
                    "summary": "Добавление выделения и заметки к материалу",
                    "parameters": [id_param],
                    "requestBody": {
                        "required": True,
                        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/HighlightCreate"}}},
                    },
                    "responses": {
                        "201": {"description": "Создано", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Highlight"}}}},
                        "400": {"description": "Некорректный JSON", "content": {"application/json": {"schema": err_ref}}},
                        "404": {"description": "Материал не найден", "content": {"application/json": {"schema": err_ref}}},
                        "422": {"description": "Ошибка валидации", "content": {"application/json": {"schema": err_ref}}},
                    },
                },
            },
        },
    }


SWAGGER_DOCS_HTML = """<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <title>HoldIt API — Swagger Docs</title>
  <style>
    body { font-family: Inter, system-ui, sans-serif; max-width: 920px; margin: 32px auto; padding: 0 20px; background: #f7f5ef; color: #101726; }
    h1 { margin-bottom: 6px; }
    .endpoint { background: #fff; border: 1px solid #eceae4; border-radius: 8px; padding: 14px 18px; margin: 12px 0; }
    .method { display: inline-block; font-weight: 700; padding: 2px 8px; border-radius: 4px; background: #101726; color: #fff; margin-right: 8px; font-size: 12px; }
    button { background: #ff6b4a; color: #fff; border: 0; padding: 8px 14px; border-radius: 6px; cursor: pointer; font-weight: 700; }
    pre { background: #101726; color: #f7f5ef; padding: 14px; border-radius: 8px; overflow-x: auto; }
  </style>
</head>
<body>
  <h1>HoldIt Local Test API (OpenAPI 3.0)</h1>
  <p>Спецификация доступна по адресу <a href="/openapi.json">/openapi.json</a>.</p>
  <div id="endpoints"></div>
  <button type="button" id="run-health">Выполнить GET /api/health</button>
  <pre id="output">Нажмите кнопку для тестового запроса...</pre>
  <script>
    fetch('/openapi.json').then(r => r.json()).then(spec => {
      const root = document.getElementById('endpoints');
      Object.entries(spec.paths).forEach(([path, methods]) => {
        Object.entries(methods).forEach(([method, meta]) => {
          const card = document.createElement('div');
          card.className = 'endpoint';
          const badge = document.createElement('span');
          badge.className = 'method';
          badge.textContent = method.toUpperCase();
          const title = document.createElement('strong');
          title.textContent = path + ' ';
          const desc = document.createElement('span');
          desc.textContent = '— ' + (meta.summary || '');
          card.append(badge, title, desc);
          root.append(card);
        });
      });
    });
    document.getElementById('run-health').addEventListener('click', async () => {
      const res = await fetch('/api/health');
      document.getElementById('output').textContent = JSON.stringify(await res.json(), null, 2);
    });
  </script>
</body>
</html>
"""


class HoldItRequestHandler(SimpleHTTPRequestHandler):
    """HTTP handler routing /api/* to HoldItRepository and static files to PROJECT_ROOT."""

    repo: HoldItRepository

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(PROJECT_ROOT), **kwargs)

    def log_message(self, format: str, *args: Any) -> None:
        if os.environ.get("HOLDIT_QUIET_SERVER") == "1":
            return
        super().log_message(format, *args)

    def _send_cors_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PATCH, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _send_json(self, status: HTTPStatus, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, status: HTTPStatus, html: str) -> None:
        body = html.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict[str, Any]:
        length_hdr = self.headers.get("Content-Length")
        if not length_hdr:
            raise ValueError("Отсутствует тело запроса JSON.")
        length = int(length_hdr)
        if length <= 0 or length > 2_000_000:
            raise ValueError("Некорректный размер тела запроса.")
        raw = self.rfile.read(length)
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Ожидался JSON-объект.")
        return data

    def do_OPTIONS(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        self._send_cors_headers()
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        if path == "/api/health":
            self._send_json(HTTPStatus.OK, self.repo.health())
            return
        if path == "/openapi.json":
            self._send_json(HTTPStatus.OK, build_openapi_spec())
            return
        if path == "/docs":
            self._send_html(HTTPStatus.OK, SWAGGER_DOCS_HTML)
            return
        if path == "/api/articles":
            qs = parse_qs(parsed.query)
            try:
                limit = int(qs.get("limit", ["50"])[0])
                offset = int(qs.get("offset", ["0"])[0])
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"detail": "Параметры limit и offset должны быть числами."})
                return
            items, total = self.repo.list_articles(
                query=qs.get("q", [""])[0],
                tag=qs.get("tag", [""])[0],
                content_type=qs.get("type", [""])[0],
                limit=limit,
                offset=offset,
            )
            self._send_json(
                HTTPStatus.OK,
                {"items": items, "total": total, "limit": max(1, min(limit, 200)), "offset": max(0, offset)},
            )
            return
        match = re.fullmatch(r"/api/articles/(\d+)", path)
        if match:
            article = self.repo.get_article(int(match.group(1)))
            if not article:
                self._send_json(HTTPStatus.NOT_FOUND, {"detail": "Материал не найден."})
                return
            self._send_json(HTTPStatus.OK, article)
            return

        decoded = unquote(path.lstrip("/"))
        candidate = (PROJECT_ROOT / decoded).resolve()
        if not candidate.is_relative_to(PROJECT_ROOT):
            self._send_json(HTTPStatus.FORBIDDEN, {"detail": "Доступ запрещён."})
            return
        rel_parts = candidate.relative_to(PROJECT_ROOT).parts
        if (
            any(part.startswith(".") for part in rel_parts)
            or candidate.suffix.lower() in {".db", ".sqlite", ".sqlite3"}
            or candidate.name.endswith((".db-wal", ".db-shm"))
        ):
            self._send_json(HTTPStatus.FORBIDDEN, {"detail": "Доступ запрещён."})
            return
        super().do_GET()

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        try:
            payload = self._read_json_body()
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"detail": str(exc)})
            return

        if path == "/api/articles":
            try:
                article, created = self.repo.create_article(payload)
            except ValueError as exc:
                self._send_json(HTTPStatus.UNPROCESSABLE_ENTITY, {"detail": str(exc)})
                return
            self._send_json(HTTPStatus.CREATED if created else HTTPStatus.OK, article)
            return

        match = re.fullmatch(r"/api/articles/(\d+)/highlights", path)
        if match:
            try:
                result = self.repo.add_highlight(int(match.group(1)), payload)
            except ValueError as exc:
                self._send_json(HTTPStatus.UNPROCESSABLE_ENTITY, {"detail": str(exc)})
                return
            if not result:
                self._send_json(HTTPStatus.NOT_FOUND, {"detail": "Материал не найден."})
                return
            highlight, created = result
            self._send_json(HTTPStatus.CREATED if created else HTTPStatus.OK, highlight)
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"detail": "Маршрут не найден."})

    def do_PATCH(self) -> None:
        path = urlparse(self.path).path
        match = re.fullmatch(r"/api/articles/(\d+)", path)
        if not match:
            self._send_json(HTTPStatus.NOT_FOUND, {"detail": "Маршрут не найден."})
            return
        try:
            payload = self._read_json_body()
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"detail": str(exc)})
            return
        try:
            updated = self.repo.update_article(int(match.group(1)), payload)
        except ValueError as exc:
            self._send_json(HTTPStatus.UNPROCESSABLE_ENTITY, {"detail": str(exc)})
            return
        if not updated:
            self._send_json(HTTPStatus.NOT_FOUND, {"detail": "Материал не найден."})
            return
        self._send_json(HTTPStatus.OK, updated)

    def do_DELETE(self) -> None:
        path = urlparse(self.path).path
        match = re.fullmatch(r"/api/articles/(\d+)", path)
        if not match:
            self._send_json(HTTPStatus.NOT_FOUND, {"detail": "Маршрут не найден."})
            return
        deleted = self.repo.delete_article(int(match.group(1)))
        if not deleted:
            self._send_json(HTTPStatus.NOT_FOUND, {"detail": "Материал не найден."})
            return
        self._send_json(HTTPStatus.OK, {"deleted": True, "id": int(match.group(1))})


def create_app_server(host: str = "127.0.0.1", port: int = 8000, db_path: Path = DEFAULT_DB_PATH) -> ThreadingHTTPServer:
    """Create configured ThreadingHTTPServer bound to the given SQLite DB."""
    repo = HoldItRepository(db_path)

    class BoundHandler(HoldItRequestHandler):
        pass

    BoundHandler.repo = repo
    return ThreadingHTTPServer((host, port), BoundHandler)


if __name__ == "__main__":
    host_env = os.environ.get("HOLDIT_HOST", "127.0.0.1")
    port_env = int(os.environ.get("HOLDIT_PORT", "8000"))
    db_env = Path(os.environ.get("HOLDIT_DB", str(DEFAULT_DB_PATH)))
    server = create_app_server(host_env, port_env, db_env)
    print(f"HoldIt server listening on http://{host_env}:{port_env}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
