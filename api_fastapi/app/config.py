"""HoldIt product API: FastAPI + PostgreSQL + JWT authentication.

The service mirrors the contract of the local test stand (api/server.py) and adds the
missing product features: accounts, per-user library isolation, SQL pagination and
full-text search (GAP-01, QA-DEF-03, QA-DEF-05).
"""

from __future__ import annotations

import os


class Settings:
    """Runtime configuration, overridable with environment variables."""

    def __init__(self) -> None:
        self.database_url = os.getenv(
            "HOLDIT_DATABASE_URL",
            "postgresql+psycopg2://holdit:holdit@db:5432/holdit",
        )
        self.jwt_secret = os.getenv("HOLDIT_JWT_SECRET", "dev-secret-change-me")
        self.jwt_ttl_seconds = int(os.getenv("HOLDIT_JWT_TTL", str(60 * 60 * 12)))
        self.page_size_default = int(os.getenv("HOLDIT_PAGE_SIZE", "50"))
        self.page_size_max = int(os.getenv("HOLDIT_PAGE_SIZE_MAX", "200"))
        origins = os.getenv("HOLDIT_CORS_ORIGINS", "*")
        self.cors_origins = [origin.strip() for origin in origins.split(",") if origin.strip()]


settings = Settings()
