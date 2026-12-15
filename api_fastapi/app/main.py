"""FastAPI application: accounts, per-user library, pagination and search."""

from __future__ import annotations

from pathlib import Path
from fastapi.staticfiles import StaticFiles
from fastapi import Depends, FastAPI, HTTPException, Query, Response, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import repository
from .config import settings
from .db import Base, engine, get_session
from .models import User
from .schemas import (
    ArticleIn,
    ArticleOut,
    ArticlePage,
    ArticlePatch,
    HealthOut,
    HighlightIn,
    HighlightOut,
    SessionOut,
    UserCredentials,
    UserOut,
)
from .security import create_token, get_current_user, hash_password, verify_password

app = FastAPI(
    title="HoldIt Product API",
    version="2.0.0",
    description=(
        "Продуктовый сервер команды № 7: FastAPI + PostgreSQL, JWT-авторизация, "
        "изоляция библиотек по пользователю, пагинация и полнотекстовый поиск."
    ),
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins or ["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def _startup() -> None:
    # In production the schema is created by migrations/001_init.sql; create_all keeps
    # local runs and tests self-contained.
    Base.metadata.create_all(bind=engine)


@app.get("/api/health", response_model=HealthOut, tags=["service"])
def health(session: Session = Depends(get_session)) -> HealthOut:
    session.execute(repository.text("SELECT 1"))
    dialect = session.bind.dialect.name if session.bind is not None else "unknown"
    return HealthOut(status="ok", db=dialect, version=app.version)


# --- authentication ----------------------------------------------------------

# Document the responses returned by the existing handlers.
AUTH_REQUIRED = {401: {"description": "Требуется действующий токен владельца."}}
ARTICLE_ACCESS = {
    **AUTH_REQUIRED,
    404: {"description": "Статья отсутствует или принадлежит другому пользователю."},
}


@app.post(
    "/api/auth/register",
    response_model=SessionOut, status_code=status.HTTP_201_CREATED,
    tags=["auth"],
    responses={409: {"description": "Адрес уже зарегистрирован."}},
)
def register(payload: UserCredentials, session: Session = Depends(get_session)) -> SessionOut:
    if repository.find_user_by_email(session, payload.email) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Пользователь с такой почтой уже существует.")
    try:
        user = repository.create_user(session, payload.email, hash_password(payload.password))
    except IntegrityError as exc:  # race on unique email
        session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Пользователь уже существует.") from exc
    return SessionOut(token=create_token(user.id), user=UserOut.model_validate(user))


@app.post(
    "/api/auth/login",
    response_model=SessionOut,
    tags=["auth"],
    responses={401: {"description": "Неверная почта или пароль."}},
)
def login(payload: UserCredentials, session: Session = Depends(get_session)) -> SessionOut:
    user = repository.find_user_by_email(session, payload.email)
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Неверная почта или пароль.")
    return SessionOut(token=create_token(user.id), user=UserOut.model_validate(user))


@app.get(
    "/api/auth/me",
    response_model=UserOut,
    tags=["auth"],
    responses=AUTH_REQUIRED,
)
def me(user: User = Depends(get_current_user)) -> UserOut:
    return UserOut.model_validate(user)


# --- library -----------------------------------------------------------------

@app.get(
    "/api/articles",
    response_model=ArticlePage,
    tags=["articles"],
    responses=AUTH_REQUIRED,
)
def list_articles(
    q: str = "",
    tag: str = "",
    type: str = "",
    limit: int = Query(default=None, ge=1),
    offset: int = Query(default=0, ge=0),
    with_text: bool = False,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> ArticlePage:
    effective_limit = min(limit or settings.page_size_default, settings.page_size_max)
    items, total = repository.list_articles(
        session,
        user,
        query=q,
        tag=tag,
        content_type=type,
        limit=effective_limit,
        offset=offset,
        with_text=with_text,
    )
    return ArticlePage(items=items, total=total, limit=effective_limit, offset=offset)


@app.post(
    "/api/articles",
    response_model=ArticleOut,
    tags=["articles"],
    response_description="Статья с этим client_id уже сохранена у владельца.",
    responses={**ARTICLE_ACCESS, 201: {"model": ArticleOut, "description": "Статья создана."}},
)
def create_article(
    payload: ArticleIn,
    response: Response,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> ArticleOut:
    try:
        article, created = repository.create_article(session, user, payload)
    except repository.NotFoundError as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return ArticleOut(**article)


@app.get(
    "/api/articles/{article_id}",
    response_model=ArticleOut,
    tags=["articles"],
    responses=ARTICLE_ACCESS,
)
def get_article(
    article_id: int,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> ArticleOut:
    try:
        return ArticleOut(**repository.get_article(session, user, article_id))
    except repository.NotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@app.patch(
    "/api/articles/{article_id}",
    response_model=ArticleOut,
    tags=["articles"],
    responses=ARTICLE_ACCESS,
)
def patch_article(
    article_id: int,
    payload: ArticlePatch,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> ArticleOut:
    try:
        return ArticleOut(**repository.update_article(session, user, article_id, payload))
    except repository.NotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


@app.delete(
    "/api/articles/{article_id}",
    status_code=status.HTTP_200_OK,
    tags=["articles"],
    responses=ARTICLE_ACCESS,
)
def delete_article(
    article_id: int,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    try:
        repository.delete_article(session, user, article_id)
    except repository.NotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return {"deleted": True, "id": article_id}


@app.post(
    "/api/articles/{article_id}/highlights",
    response_model=HighlightOut,
    tags=["highlights"],
    response_description="В статье уже есть выделение с этим client_id.",
    responses={**ARTICLE_ACCESS, 201: {"model": HighlightOut, "description": "Выделение создано."}},
)
def add_highlight(
    article_id: int,
    payload: HighlightIn,
    response: Response,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> HighlightOut:
    try:
        highlight, created = repository.add_highlight(session, user, article_id, payload)
    except repository.NotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return HighlightOut(**highlight)


# Serve the library on the same origin as the API. Never expose the project root.
_library = Path(__file__).resolve().parents[2] / "app"
if _library.is_dir():
    app.mount("/app", StaticFiles(directory=_library, html=True), name="library")
