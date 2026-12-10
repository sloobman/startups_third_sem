-- HoldIt product API schema (PostgreSQL 16).
-- Applied automatically by docker-compose on first start.

CREATE TABLE IF NOT EXISTS users (
    id            SERIAL PRIMARY KEY,
    email         VARCHAR(255) NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS articles (
    id              SERIAL PRIMARY KEY,
    user_id         INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    client_id       VARCHAR(120) NOT NULL,
    url             VARCHAR(2048) NOT NULL,
    title           VARCHAR(512) NOT NULL,
    content_type    VARCHAR(16) NOT NULL DEFAULT 'article',
    cleaned_text    TEXT NOT NULL DEFAULT '',
    summary         VARCHAR(512) NOT NULL DEFAULT '',
    tags_json       TEXT NOT NULL DEFAULT '[]',
    word_count      INTEGER NOT NULL DEFAULT 0,
    reading_minutes INTEGER NOT NULL DEFAULT 1,
    is_archived     BOOLEAN NOT NULL DEFAULT false,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_articles_user_client UNIQUE (user_id, client_id)
);

CREATE TABLE IF NOT EXISTS highlights (
    id          SERIAL PRIMARY KEY,
    article_id  INTEGER NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
    client_id   VARCHAR(120) NOT NULL,
    quote       TEXT NOT NULL,
    note        TEXT NOT NULL DEFAULT '',
    color       VARCHAR(16) NOT NULL DEFAULT 'coral',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_highlights_article_client UNIQUE (article_id, client_id)
);

CREATE INDEX IF NOT EXISTS idx_articles_user ON articles(user_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_highlights_article ON highlights(article_id);

-- Полнотекстовый поиск по библиотеке (NFR-02, QA-DEF-05).
CREATE INDEX IF NOT EXISTS idx_articles_fts ON articles
    USING GIN (to_tsvector('russian',
        coalesce(title, '') || ' ' || coalesce(cleaned_text, '') || ' ' || coalesce(tags_json, '')));
