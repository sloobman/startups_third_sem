"""Regression tests for the QA defects found by R. L. Murtazin (QA-DEF-01–QA-DEF-05)."""

from __future__ import annotations

from pathlib import Path
import shutil
import statistics
import tempfile
import time
import unittest

from api.server import HoldItRepository, clean_html_content

ROOT = Path(__file__).resolve().parent.parent


def _repo(tmp: str) -> HoldItRepository:
    return HoldItRepository(Path(tmp) / "holdit_qa.db")


class QaDefectTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="holdit_qa_")
        self.repo = _repo(self.tmp)

    def tearDown(self) -> None:
        # QA-DEF-01: the repository must not keep SQLite handles open, otherwise
        # removing the database fails with PermissionError on Windows.
        shutil.rmtree(self.tmp)

    def _article(self, title: str = "Статья", text: str = "Тело статьи", client_id: str = "c1") -> dict:
        article, _ = self.repo.create_article(
            {
                "url": f"https://example.org/{client_id}",
                "title": title,
                "raw_html": f"<article><h1>{title}</h1><p>{text}</p></article>",
                "client_id": client_id,
            }
        )
        return article

    # QA-DEF-01 ---------------------------------------------------------
    def test_qa_def_01_connections_are_closed(self) -> None:
        article = self._article()
        for _ in range(5):
            self.repo.list_articles(limit=10, offset=0)
            self.repo.get_article(article["id"])
        # tearDown deletes the directory; on Windows an open handle raises PermissionError.
        self.assertTrue(Path(self.tmp).exists())

    # QA-DEF-03 ---------------------------------------------------------
    def test_qa_def_03_highlight_is_idempotent(self) -> None:
        article = self._article()
        payload = {"quote": "Тело", "note": "Заметка", "color": "coral", "client_id": "hl-1"}

        first, created = self.repo.add_highlight(article["id"], payload)
        second, created_again = self.repo.add_highlight(article["id"], payload)

        self.assertTrue(created)
        self.assertFalse(created_again)
        self.assertEqual(first["id"], second["id"])
        stored = self.repo.get_article(article["id"])
        self.assertEqual(stored["highlights_count"], 1)

    def test_qa_def_03_client_id_is_mandatory(self) -> None:
        article = self._article()
        with self.assertRaises(ValueError):
            self.repo.add_highlight(article["id"], {"quote": "Без идентификатора"})

    # QA-DEF-04 ---------------------------------------------------------
    def test_qa_def_04_navigation_and_infobox_are_removed(self) -> None:
        html = """
        <html><body>
          <div role="navigation">Navigation | index | modules | next | previous</div>
          <div id="p-lang"><ul><li>Deutsch</li><li>Español</li><li>Français</li></ul></div>
          <table class="infobox"><tr><td>Тип</td><td>База данных</td></tr></table>
          <article>
            <h1>IndexedDB</h1>
            <p>IndexedDB — это транзакционная база данных в браузере.</p>
            <p>Она хранит структурированные данные и файлы.</p>
          </article>
        </body></html>
        """
        title, text = clean_html_content(html)

        self.assertEqual(title, "IndexedDB")
        self.assertIn("транзакционная база данных", text)
        for noise in ("Navigation", "Deutsch", "Español", "Français", "База данных"):
            self.assertNotIn(noise, text, f"В очищенном тексте остался мусор: {noise}")

    def test_qa_def_04_parsers_share_noise_rules(self) -> None:
        cleaner = (ROOT / "app" / "cleaner.js").read_text(encoding="utf-8")
        content = (ROOT / "extension" / "content.js").read_text(encoding="utf-8")
        for source in (cleaner, content):
            self.assertIn("[role='navigation']", source)
            self.assertIn(".infobox", source)
            self.assertIn("#p-lang", source)

    # QA-DEF-02 ---------------------------------------------------------
    def test_qa_def_02_button_contrast_meets_wcag(self) -> None:
        def luminance(hex_color: str) -> float:
            value = hex_color.lstrip("#")
            channels = [int(value[i : i + 2], 16) / 255 for i in (0, 2, 4)]
            linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
            return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

        def contrast(fg: str, bg: str) -> float:
            first, second = luminance(fg), luminance(bg)
            lighter, darker = max(first, second), min(first, second)
            return (lighter + 0.05) / (darker + 0.05)

        accent = "#ff6b4a"  # --accent in app.css / popup.css
        import re

        for css_file, selector in (("app/app.css", ".primary-btn"), ("extension/popup.css", ".btn-save")):
            source = (ROOT / css_file).read_text(encoding="utf-8")
            blocks = [m.group(1) for m in re.finditer(rf"{re.escape(selector)}\s*\{{([^}}]*)\}}", source)]
            block = next(b for b in blocks if "color:" in b)
            color = next(line for line in block.splitlines() if "color:" in line)
            fg = color.split(":", 1)[1].strip().rstrip(";").strip()
            ratio = contrast(fg, accent)
            self.assertGreaterEqual(
                ratio, 4.5, f"{css_file}: контраст {ratio:.2f}:1 ниже нормы WCAG AA 4,5:1"
            )

    # QA-DEF-05 ---------------------------------------------------------
    def test_qa_def_05_search_and_pagination_scale(self) -> None:
        filler = "IndexedDB хранит структурированные данные в браузере. " * 8
        for idx in range(1200):
            self.repo.create_article(
                {
                    "client_id": f"bulk-{idx}",
                    "url": f"https://example.org/bulk/{idx}",
                    "title": f"Материал {idx}",
                    "content": f"{filler} Уникальный маркер material-{idx}.",
                }
            )

        page, total = self.repo.list_articles(limit=25, offset=0)
        self.assertEqual(total, 1200)
        self.assertEqual(len(page), 25)
        self.assertNotIn("cleaned_text", page[0])

        found, found_total = self.repo.list_articles(query="material-777", limit=10)
        self.assertEqual(found_total, 1)
        self.assertEqual(found[0]["title"], "Материал 777")

        tail, tail_total = self.repo.list_articles(limit=25, offset=1175)
        self.assertEqual(tail_total, 1200)
        self.assertEqual(len(tail), 25)

        timings = []
        for _ in range(5):
            start = time.perf_counter()
            self.repo.list_articles(query="material-777", limit=25)
            timings.append((time.perf_counter() - start) * 1000)
        median_ms = statistics.median(timings)
        self.assertLess(median_ms, 500.0, f"Поиск по 1 200 записям занял {median_ms:.1f} мс")


if __name__ == "__main__":
    unittest.main()
