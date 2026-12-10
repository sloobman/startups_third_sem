"""Pydantic schemas for requests and responses."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field


ContentType = Literal["article", "post", "pdf"]
HighlightColor = Literal["coral", "amber", "mint"]


class UserCredentials(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: EmailStr
    created_at: datetime


class SessionOut(BaseModel):
    token: str
    token_type: str = "bearer"
    user: UserOut


class HighlightIn(BaseModel):
    client_id: str = Field(min_length=1, max_length=120)
    quote: str = Field(min_length=1)
    note: str = ""
    color: HighlightColor = "coral"


class HighlightOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    client_id: str
    quote: str
    note: str
    color: str
    created_at: datetime


class ArticleIn(BaseModel):
    client_id: str = Field(min_length=1, max_length=120)
    url: str
    title: str | None = None
    content_type: ContentType = "article"
    tags: list[str] = Field(default_factory=list)
    raw_html: str = ""
    content: str = ""


class ArticlePatch(BaseModel):
    title: str | None = None
    tags: list[str] | None = None
    is_archived: bool | None = None


class ArticleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    client_id: str
    url: str
    title: str
    content_type: ContentType
    summary: str
    tags: list[str]
    word_count: int
    reading_minutes: int
    is_archived: bool
    created_at: datetime
    updated_at: datetime
    highlights_count: int = 0
    highlights: list[HighlightOut] = Field(default_factory=list)
    cleaned_text: str | None = None


class ArticlePage(BaseModel):
    items: list[ArticleOut]
    total: int
    limit: int
    offset: int


class HealthOut(BaseModel):
    status: str
    db: str
    version: str
