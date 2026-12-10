"""Shared HTML cleaning and reading metrics for the HoldIt backend.

Both the local test stand (api/server.py) and the FastAPI service (api_fastapi) use this
module, so the client-side cleaner, the stand and the product server cannot diverge
(QA-DEF-04).
"""

from __future__ import annotations

from html.parser import HTMLParser
import re


class _ArticleHTMLCleaner(HTMLParser):
    """Extracts readable text and title while stripping scripts, ads, navigation and infoboxes."""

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
    # Оболочка документа и основной контент не могут быть «шумом» по имени класса.
    _SHELL_TAGS = {"html", "body", "head", "main", "article", "title"}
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
        "breadcrumb",
        "related",
        "share",
        "social",
        "toc",
    )
    # Отличительные имена контейнеров реальных сайтов, которые не ловятся по границам слов.
    _NOISE_SUBSTRINGS = (
        "sphinxsidebar",
        "vector-menu",
        "vector-toc",
        "infobox",
        "navbox",
        "p-lang",
        "mw-editsection",
        "breadcrumb",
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
        is_noise = is_noise or any(sig in marker for sig in self._NOISE_SUBSTRINGS)
        is_role_noise = role in self._SKIP_ROLES
        aria_hidden = attr_map.get("aria-hidden", "").lower() == "true"

        if tag_l in self._SHELL_TAGS:
            # Классы <html>/<body> содержат служебные токены вроде vector-toc-available:
            # по ним нельзя удалять оболочку документа или основной контент.
            is_noise = False
            is_role_noise = False
            aria_hidden = False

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


def compute_reading_metrics(text: str) -> tuple[int, int]:
    """Return (word_count, reading_minutes) assuming 200 words/min."""
    words = len(re.findall(r"\S+", text))
    minutes = max(1, (words + 199) // 200) if words else 1
    return words, minutes
