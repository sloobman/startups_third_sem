"""Database queries: per-user isolation, pagination and dialect-aware full-text search."""

from __future__ import annotations

import json

from sqlalchemy import func, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session, selectinload

from api.cleaning import clean_html_content, compute_reading_metrics

from .models import Article, Highlight, User


class NotFoundError(LookupError):
    """Requested object does not exist or belongs to another user."""


def create_user(session: Session, email: str, password_hash: str) -> User:
    user = User(email=email.lower(), password_hash=password_hash)
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


def find_user_by_email(session: Session, email: str) -> User | None:
    return session.scalar(select(User).where(User.email == email.lower()))


def _serialize(article: Article, include_text: bool, include_highlights: bool) -> dict:
    data = {
        "id": article.id,
        "client_id": article.client_id,
        "url": article.url,
        "title": article.title,
        "content_type": article.content_type,
        "summary": article.summary,
        "tags": json.loads(article.tags_json or "[]"),
        "word_count": article.word_count,
        "reading_minutes": article.reading_minutes,
        "is_archived": article.is_archived,
        "created_at": article.created_at,
        "updated_at": article.updated_at,
        "highlights_count": len(article.highlights) if include_highlights else 0,
        "highlights": [
            {
                "id": h.id,
                "client_id": h.client_id,
                "quote": h.quote,
                "note": h.note,
                "color": h.color,
                "created_at": h.created_at,
            }
            for h in (article.highlights if include_highlights else [])
        ],
    }
    if include_text:
        data["cleaned_text"] = article.cleaned_text
    return data


def list_articles(
    session: Session,
    user: User,
    query: str = "",
    tag: str = "",
    content_type: str = "",
    limit: int = 50,
    offset: int = 0,
    with_text: bool = False,
) -> tuple[list[dict], int]:
    """Return one page of the user's library and the total number of matches."""
    statement = select(Article).where(Article.user_id == user.id)

    if content_type:
        statement = statement.where(Article.content_type == content_type.strip().lower())
    if tag:
        statement = statement.where(Article.tags_json.like(f'%"{tag.strip().lower()}"%'))

    query_text = query.strip()
    if query_text:
        if session.bind is not None and session.bind.dialect.name == "postgresql":
            # PostgreSQL full-text search with the GIN index (see migrations/001_init.sql).
            statement = statement.where(
                text(
                    "to_tsvector('russian', coalesce(articles.title,'') || ' ' || "
                    "coalesce(articles.cleaned_text,'') || ' ' || coalesce(articles.tags_json,'')) "
                    "@@ plainto_tsquery('russian', :q)"
                )
            ).params(q=query_text)
        else:
            pattern = f"%{query_text.lower()}%"
            statement = statement.where(
                or_(
                    func.lower(Article.title).like(pattern),
                    func.lower(Article.cleaned_text).like(pattern),
                    func.lower(Article.tags_json).like(pattern),
                )
            )

    total = session.scalar(
        select(func.count()).select_from(statement.order_by(None).subquery())
    ) or 0

    page = session.scalars(
        statement.options(selectinload(Article.highlights))
        .order_by(Article.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()

    items = []
    for article in page:
        data = _serialize(article, include_text=with_text, include_highlights=with_text)
        data["highlights_count"] = len(article.highlights)
        items.append(data)
    return items, int(total)


def get_article(session: Session, user: User, article_id: int) -> dict:
    article = session.scalar(
        select(Article)
        .where(Article.id == article_id, Article.user_id == user.id)
        .options(selectinload(Article.highlights))
    )
    if article is None:
        raise NotFoundError("Материал не найден.")
    return _serialize(article, include_text=True, include_highlights=True)


def _store_once(session: Session, model, values: dict, parent: str):
    """The unique index, rather than a preflight SELECT, decides who creates the row."""
    dialect = session.get_bind().dialect.name
    insert = {"postgresql": pg_insert, "sqlite": sqlite_insert}[dialect]
    keys = [parent, "client_id"]
    stmt = (
        insert(model).values(**values)
        .on_conflict_do_nothing(index_elements=keys)
        .returning(model.id)
    )
    created_id = session.scalar(stmt)
    # A separate statement sees the committed winner under READ COMMITTED.
    lookup = select(model).filter_by(**{k: values[k] for k in keys})
    if model is Article:
        lookup = lookup.options(selectinload(Article.highlights))
    record = session.scalar(lookup)
    if record is None:
        session.rollback()
        raise NotFoundError("Запись удалена во время сохранения.")
    session.commit()
    return record, created_id is not None


def create_article(session: Session, user: User, payload) -> tuple[dict, bool]:
    existing = session.scalar(
        select(Article).where(Article.user_id == user.id, Article.client_id == payload.client_id)
        .options(selectinload(Article.highlights))
    )
    if existing is not None:
        return _serialize(existing, include_text=True, include_highlights=True), False

    url = payload.url.strip()
    if not (url.startswith("http://") or url.startswith("https://")):
        raise ValueError("Поле url должно быть корректным адресом http:// или https://.")

    extracted_title, cleaned = clean_html_content(payload.raw_html or payload.content)
    cleaned_text = cleaned.strip()
    if not cleaned_text:
        raise ValueError("Содержимое статьи не может быть пустым после очистки.")

    title = (payload.title or extracted_title or "").strip()
    if not title:
        raise ValueError("Поле title обязательно, если заголовок не удалось извлечь из HTML.")

    words, minutes = compute_reading_metrics(cleaned_text)
    tags = sorted({t.strip() for t in payload.tags if t.strip()})

    values = dict(
        user_id=user.id,
        client_id=payload.client_id,
        url=url,
        title=title,
        content_type=payload.content_type,
        cleaned_text=cleaned_text,
        summary=cleaned_text[:180].rstrip() + ("..." if len(cleaned_text) > 180 else ""),
        tags_json=json.dumps(tags, ensure_ascii=False),
        word_count=words,
        reading_minutes=minutes,
    )
    article, created = _store_once(session, Article, values, "user_id")
    return _serialize(article, include_text=True, include_highlights=True), created


def update_article(session: Session, user: User, article_id: int, payload) -> dict:
    article = session.scalar(select(Article).where(Article.id == article_id, Article.user_id == user.id))
    if article is None:
        raise NotFoundError("Материал не найден.")

    if payload.title is not None:
        title = payload.title.strip()
        if not title:
            raise ValueError("Поле title не может быть пустым.")
        article.title = title
    if payload.tags is not None:
        article.tags_json = json.dumps(sorted({t.strip() for t in payload.tags if t.strip()}), ensure_ascii=False)
    if payload.is_archived is not None:
        article.is_archived = payload.is_archived

    session.commit()
    session.refresh(article)
    return _serialize(article, include_text=True, include_highlights=True)


def delete_article(session: Session, user: User, article_id: int) -> None:
    article = session.scalar(select(Article).where(Article.id == article_id, Article.user_id == user.id))
    if article is None:
        raise NotFoundError("Материал не найден.")
    session.delete(article)
    session.commit()


def add_highlight(session: Session, user: User, article_id: int, payload) -> tuple[dict, bool]:
    article = session.scalar(
        select(Article)
        .where(Article.id == article_id, Article.user_id == user.id)
        .options(selectinload(Article.highlights))
    )
    if article is None:
        raise NotFoundError("Материал не найден.")

    existing = session.scalar(
        select(Highlight).where(
            Highlight.article_id == article_id,
            Highlight.client_id == payload.client_id,
        )
    )
    if existing is not None:
        return {
            "id": existing.id,
            "client_id": existing.client_id,
            "quote": existing.quote,
            "note": existing.note,
            "color": existing.color,
            "created_at": existing.created_at,
        }, False

    values = dict(
        article_id=article_id,
        client_id=payload.client_id,
        quote=payload.quote,
        note=payload.note,
        color=payload.color,
    )
    highlight, created = _store_once(session, Highlight, values, "article_id")
    return {
        "id": highlight.id,
        "client_id": highlight.client_id,
        "quote": highlight.quote,
        "note": highlight.note,
        "color": highlight.color,
        "created_at": highlight.created_at,
    }, created
