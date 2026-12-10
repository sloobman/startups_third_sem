"""Extended QA suite: offline restart persistence, mid-request drop, highlight dedup, real-site cleaning, Tab & WCAG contrast.

Usage (from repository root):
    python tests/qa_reliability_security_a11y.py
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import gc
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

import httpx

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUT_JSON = PROJECT_ROOT / "docs" / "testing" / "qa_extended_results.json"

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from api.server import HoldItRepository, clean_html_content, create_app_server
from tests.e2e_browser import SimpleCDPClient

# В v0.2 здесь подменялся HoldItRepository._connect() обёрткой, закрывающей соединение.
# Начиная с v0.3 закрытие встроено в HoldItRepository._db(), поэтому подмена удалена:
# иначе она ломает штатный код и маскирует регрессию.


def find_chrome_binary() -> str:
    env_bin = os.environ.get("CHROME_BIN")
    if env_bin and Path(env_bin).exists():
        return env_bin
    for candidate in ("google-chrome", "chromium", "chromium-browser", "chrome"):
        found = shutil.which(candidate)
        if found:
            return found
    for win_path in (
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ):
        if Path(win_path).exists():
            return win_path
    raise RuntimeError("Google Chrome / Chromium binary not found")


def start_chrome(user_data_dir: str):
    chrome_bin = find_chrome_binary()
    proc = subprocess.Popen(
        [
            chrome_bin,
            "--headless=new",
            "--no-sandbox",
            "--disable-gpu",
            f"--user-data-dir={user_data_dir}",
            "--remote-debugging-port=0",
            "about:blank",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    cdp_port = None
    deadline = time.time() + 10
    while time.time() < deadline:
        line = proc.stderr.readline().decode("utf-8", "ignore")
        m = re.search(r"ws://127\.0\.0\.1:(\d+)/", line)
        if m:
            cdp_port = int(m.group(1))
            break
    if cdp_port is None:
        raise RuntimeError("Failed to start Chrome CDP")
    time.sleep(0.7)
    targets = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{cdp_port}/json/list").read())
    page_target = next(t for t in targets if t.get("type") == "page")
    client = SimpleCDPClient(page_target["webSocketDebuggerUrl"], timeout=20.0)
    return proc, client


def rel_luminance(hex_color: str) -> float:
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))

    def lin(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def contrast_ratio(fg: str, bg: str) -> float:
    l1 = rel_luminance(fg)
    l2 = rel_luminance(bg)
    hi, lo = max(l1, l2), min(l1, l2)
    return round((hi + 0.05) / (lo + 0.05), 2)


def _css_value(css_path: Path, pattern: str, fallback: str) -> str:
    """Read the first matching colour from a stylesheet instead of assuming it."""
    import re

    source = css_path.read_text(encoding="utf-8")
    match = re.search(pattern, source)
    return match.group(1) if match else fallback


def _button_color(css_path: Path, selector: str, fallback: str = "#ffffff") -> str:
    import re

    source = css_path.read_text(encoding="utf-8")
    for block in re.finditer(rf"{re.escape(selector)}\s*\{{([^}}]*)\}}", source):
        color = re.search(r"(?<!-)color:\s*(#[0-9a-fA-F]{3,8})", block.group(1))
        if color:
            return color.group(1)
    return fallback


def check_wcag_contrast() -> list[dict]:
    css_app = PROJECT_ROOT / "app" / "app.css"
    css_popup = PROJECT_ROOT / "extension" / "popup.css"
    accent = _css_value(css_app, r"--accent:\s*(#[0-9a-fA-F]{3,8})", "#ff6b4a")
    pairs = [
        ("app/index.html (.primary-btn)", _button_color(css_app, ".primary-btn"), accent, "Кнопка сохранения/действия (13 px)"),
        ("extension/popup.html (.btn-save)", _button_color(css_popup, ".btn-save"), accent, "Кнопка «Сохранить в библиотеку» (12 px)"),
        ("app/index.html (body текст)", "#101726", "#ffffff", "Основной текст карточек и читалки (14–16 px)"),
        ("app/index.html (.muted подписи)", "#59616b", "#ffffff", "Метки форм и метрики (12 px)"),
        ("app/index.html (.muted на #f7f5ef)", "#59616b", "#f7f5ef", "Вторичный текст на бумажном фоне (13 px)"),
        ("app/index.html (.danger-btn)", "#991b1b", "#fee2e2", "Кнопка «Удалить» (13 px)"),
        ("app/index.html (.secondary-btn)", "#f7f5ef", "#101726", "Тёмная кнопка в форме (13 px)"),
        ("app/index.html (.sync-badge онлайн)", "#a7f3d0", "#132c31", "Индикатор «Онлайн» в шапке (12 px)"),
    ]
    out = []
    for loc, fg, bg, desc in pairs:
        ratio = contrast_ratio(fg, bg)
        out.append({
            "location": loc,
            "fg": fg,
            "bg": bg,
            "desc": desc,
            "ratio": ratio,
            "wcag_aa_normal_4_5": ratio >= 4.5,
        })
    return out


def fetch_real_sites() -> list[dict]:
    urls = [
        ("MDN IndexedDB", "https://developer.mozilla.org/en-US/docs/Web/API/IndexedDB_API"),
        ("Python sqlite3 docs", "https://docs.python.org/3/library/sqlite3.html"),
        ("Wikipedia IndexedDB", "https://en.wikipedia.org/wiki/Indexed_Database_API"),
    ]
    pages = []
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) HoldItQA/1.0"}
    for name, url in urls:
        try:
            r = httpx.get(url, headers=headers, timeout=15.0, follow_redirects=True)
            pages.append({"name": name, "url": url, "status": r.status_code, "html": r.text})
        except Exception as exc:
            pages.append({"name": name, "url": url, "status": 0, "error": str(exc), "html": ""})
    return pages


def main() -> None:
    report: dict = {
        "metadata": {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "os": f"{platform.system()} {platform.release()} ({platform.version()})",
            "python_version": platform.python_version(),
        },
        "wcag_contrast": check_wcag_contrast(),
    }

    tmpdir = tempfile.TemporaryDirectory()
    db_path = Path(tmpdir.name) / "qa_ext.db"
    server = create_app_server("127.0.0.1", 0, db_path)
    port = server.server_address[1]
    base_url = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()

    # 1. Highlight deduplication test on API
    r_art = httpx.post(
        f"{base_url}/api/articles",
        json={
            "client_id": "qa-hl-1",
            "url": "https://example.org/hl",
            "raw_html": "<article><h1>HL</h1><p>Quote text here.</p></article>",
        },
        timeout=5.0,
    )
    aid = r_art.json()["id"]
    hl_body = {"quote": "Quote text here.", "note": "Повторный тест", "color": "coral"}
    r_h1 = httpx.post(f"{base_url}/api/articles/{aid}/highlights", json=hl_body, timeout=5.0)
    r_h2 = httpx.post(f"{base_url}/api/articles/{aid}/highlights", json=hl_body, timeout=5.0)
    art_after = httpx.get(f"{base_url}/api/articles/{aid}", timeout=5.0).json()
    report["highlight_dedup_api"] = {
        "first_status": r_h1.status_code,
        "second_status": r_h2.status_code,
        "highlights_count_after_retry": art_after["highlights_count"],
        "duplicate_created": art_after["highlights_count"] > 1,
    }

    # 2. Real websites cleaning test (server + Chrome cleaner.js)
    sites = fetch_real_sites()
    real_site_results = []

    chrome_dir = tempfile.mkdtemp(prefix="holdit-qa-ext-")
    proc, page = start_chrome(chrome_dir)
    ver_info = page.call("Browser.getVersion") or {}
    report["metadata"]["chrome_version"] = ver_info.get("product", "Chrome")

    try:
        page.set_viewport(1280, 800)
        page.navigate(f"{base_url}/app/index.html")

        for s in sites:
            if not s["html"]:
                real_site_results.append({"name": s["name"], "url": s["url"], "status": s["status"], "error": s.get("error")})
                continue
            srv_title, srv_text = clean_html_content(s["html"])
            cli_res = page.evaluate(
                f"""(async () => {{
                  const {{ cleanArticleInput }} = await import('./cleaner.js');
                  const raw = {json.dumps(s["html"])};
                  const out = cleanArticleInput(raw, '');
                  return {{
                    title: out.title,
                    chars: out.cleanedText.length,
                    words: out.wordCount,
                    preview: out.cleanedText.slice(0, 220),
                    hasScriptTagLeak: /<script\\b|onerror=/i.test(out.cleanedText)
                  }};
                }})()"""
            )
            real_site_results.append({
                "name": s["name"],
                "url": s["url"],
                "http_status": s["status"],
                "raw_bytes": len(s["html"]),
                "server_title": srv_title,
                "server_chars": len(srv_text),
                "client_title": cli_res["title"],
                "client_chars": cli_res["chars"],
                "client_words": cli_res["words"],
                "client_preview": cli_res["preview"],
                "has_script_tag_leak": cli_res["hasScriptTagLeak"],
                "parity_diff_chars": abs(len(srv_text) - cli_res["chars"]),
            })
        report["real_sites_cleaning"] = real_site_results

        # 3. Keyboard Tab traversal check on index.html, app/index.html, extension/popup.html
        tab_checks = {}
        for path in ("/index.html", "/app/index.html", "/extension/popup.html"):
            page.navigate(f"{base_url}{path}")
            focused_items = []
            for _ in range(8):
                page.call("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Tab", "code": "Tab", "windowsVirtualKeyCode": 9})
                page.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Tab", "code": "Tab", "windowsVirtualKeyCode": 9})
                info = page.evaluate(
                    """(() => {
                      const el = document.activeElement;
                      if (!el) return null;
                      const cs = getComputedStyle(el);
                      return {
                        tag: el.tagName,
                        id: el.id || null,
                        cls: el.className || null,
                        outlineColor: cs.outlineColor,
                        outlineStyle: cs.outlineStyle,
                        outlineWidth: cs.outlineWidth
                      };
                    })()"""
                )
                focused_items.append(info)
            tab_checks[path] = focused_items
        report["keyboard_tab_check"] = tab_checks

        # 4. Mid-request network drop test
        page.navigate(f"{base_url}/app/index.html")
        page.call("Network.enable")
        page.call(
            "Network.emulateNetworkConditions",
            {"offline": True, "latency": 0, "downloadThroughput": -1, "uploadThroughput": -1},
        )
        mid_drop = page.evaluate(
            """(async () => {
              const { getSyncQueue } = await import('./db.js');
              document.getElementById('input-url').value = 'https://example.org/mid-drop';
              document.getElementById('input-title').value = 'Mid Drop Article';
              document.getElementById('input-html').value = '<p>Saved during network drop.</p>';
              document.getElementById('save-submit').click();
              await new Promise((r) => setTimeout(r, 350));
              const q = await getSyncQueue();
              return {
                feedback: document.getElementById('form-feedback').textContent,
                badge: document.getElementById('sync-status').textContent,
                queueLen: q.length,
                titles: Array.from(document.querySelectorAll('.article-card strong')).map((e) => e.textContent)
              };
            })()"""
        )
        page.call(
            "Network.emulateNetworkConditions",
            {"offline": False, "latency": 0, "downloadThroughput": -1, "uploadThroughput": -1},
        )
        report["mid_request_network_drop"] = mid_drop

        # 5. Offline restart persistence test
        page.evaluate(
            """(async () => {
              document.getElementById('toggle-offline').click();
              await new Promise((r) => setTimeout(r, 150));
              document.getElementById('input-url').value = 'https://example.org/persist-restart';
              document.getElementById('input-title').value = 'Persist Across Restart';
              document.getElementById('input-html').value = '<p>Offline persistent body text.</p>';
              document.getElementById('save-submit').click();
              await new Promise((r) => setTimeout(r, 350));
            })()"""
        )
    finally:
        page.close()
        proc.terminate()
        proc.wait(timeout=5)

    server.shutdown()
    server.server_close()

    server2 = create_app_server("127.0.0.1", port, db_path)
    th2 = threading.Thread(target=server2.serve_forever, daemon=True)
    th2.start()
    proc2, page2 = start_chrome(chrome_dir)
    try:
        page2.set_viewport(1280, 800)
        page2.call("Network.enable")
        page2.call("Network.setBlockedURLs", {"urls": ["*/api/*"]})
        page2.navigate(f"http://127.0.0.1:{port}/app/index.html")
        time.sleep(0.4)
        offline_reopen = page2.evaluate(
            """(async () => {
              const { getAllLocalArticles, getSyncQueue } = await import('./db.js');
              const arts = await getAllLocalArticles();
              const q = await getSyncQueue();
              return {
                indexedDbCount: arts.length,
                uiCardsCount: document.querySelectorAll('.article-card').length,
                hasPersistArticleInUi: Array.from(document.querySelectorAll('.article-card strong')).some((e) => e.textContent === 'Persist Across Restart'),
                queueLenWhileOffline: q.length
              };
            })()"""
        )
        page2.call("Network.setBlockedURLs", {"urls": []})
        page2.evaluate(
            """(async () => {
              document.getElementById('sync-now').click();
              await new Promise((r) => setTimeout(r, 450));
            })()"""
        )
        reopen_check = page2.evaluate(
            """(async () => {
              const { getSyncQueue } = await import('./db.js');
              const q = await getSyncQueue();
              return { queueLenAfterOnlineSync: q.length };
            })()"""
        )
        reopen_check.update(offline_reopen)
        server_check = httpx.get(f"http://127.0.0.1:{port}/api/articles", timeout=5.0).json()
        reopen_check["server_synced_titles"] = [a["title"] for a in server_check["items"]]
        report["offline_restart_persistence"] = reopen_check
    finally:
        page2.close()
        proc2.terminate()
        proc2.wait(timeout=5)
        server2.shutdown()
        server2.server_close()
        gc.collect()
        tmpdir.cleanup()
        shutil.rmtree(chrome_dir, ignore_errors=True)

    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Saved {OUT_JSON}")


if __name__ == "__main__":
    main()
