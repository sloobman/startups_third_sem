"""Reproducible headless Chromium CDP E2E suite for HoldIt (T-01..T-11 & MV3 SW).

Runs against a live temporary HoldIt API/static server and Google Chrome headless
or Edge. The MV3 test requires api_fastapi/requirements.txt and a free port 8000.
Usage:
    python3 tests/e2e_browser.py
    python3 -m unittest tests/e2e_browser.py -v
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from urllib.parse import urlparse
import urllib.request

import httpx

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from api.server import create_app_server

VIEWPORT_WIDTHS = (320, 375, 768, 1024, 1280, 1440)


def _find_chrome_binary() -> str:
    configured = os.environ.get("HOLDIT_BROWSER")
    if configured:
        return configured
    for candidate in ("google-chrome", "chromium", "chromium-browser"):
        found = shutil.which(candidate)
        if found:
            return found
    # Windows and macOS install Chrome outside PATH.
    platform_candidates = [
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
        Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe",
        Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    ]
    for path in platform_candidates:
        if str(path) and path.exists():
            return str(path)
    raise RuntimeError("Set HOLDIT_BROWSER to a Chromium browser executable")


class SimpleCDPClient:
    """Minimal RFC 6455 WebSocket client for Chrome DevTools Protocol."""

    def __init__(self, ws_url: str, timeout: float = 15.0) -> None:
        parsed = urlparse(ws_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 80
        path = parsed.path or "/"
        self._sock = socket.create_connection((host, port), timeout=timeout)
        self._sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        handshake = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self._sock.sendall(handshake.encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise RuntimeError("WebSocket handshake closed unexpectedly")
            buf += chunk
        header_end = buf.index(b"\r\n\r\n") + 4
        headers = buf[:header_end].decode("latin1")
        if "101" not in headers.splitlines()[0]:
            raise RuntimeError(f"WebSocket handshake failed: {headers.splitlines()[0]}")
        self._extra = buf[header_end:]
        self._msg_id = 0

    def close(self) -> None:
        try:
            self._sock.close()
        except OSError:
            pass

    def _recv_exact(self, n: int) -> bytes:
        chunks = []
        remaining = n
        if self._extra:
            take = self._extra[:remaining]
            chunks.append(take)
            self._extra = self._extra[len(take):]
            remaining -= len(take)
        while remaining > 0:
            data = self._sock.recv(remaining)
            if not data:
                raise EOFError("WebSocket connection closed")
            chunks.append(data)
            remaining -= len(data)
        return b"".join(chunks)

    def _send_frame(self, payload: bytes, opcode: int = 0x1) -> None:
        mask = os.urandom(4)
        length = len(payload)
        header = bytearray([0x80 | opcode])
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self._sock.sendall(bytes(header) + masked)

    def _recv_frame(self) -> tuple[int, bytes]:
        while True:
            b1, b2 = self._recv_exact(2)
            opcode = b1 & 0x0F
            masked = bool(b2 & 0x80)
            length = b2 & 0x7F
            if length == 126:
                (length,) = struct.unpack("!H", self._recv_exact(2))
            elif length == 127:
                (length,) = struct.unpack("!Q", self._recv_exact(8))
            mask_key = self._recv_exact(4) if masked else b""
            data = self._recv_exact(length)
            if masked:
                data = bytes(b ^ mask_key[i % 4] for i, b in enumerate(data))
            if opcode == 0x9:  # ping
                self._send_frame(data, opcode=0xA)
                continue
            if opcode == 0x8:  # close
                raise EOFError("WebSocket closed by peer")
            return opcode, data

    def call(self, method: str, params: dict | None = None) -> dict:
        self._msg_id += 1
        req_id = self._msg_id
        self._send_frame(json.dumps({"id": req_id, "method": method, "params": params or {}}).encode("utf-8"))
        while True:
            _, raw = self._recv_frame()
            msg = json.loads(raw.decode("utf-8"))
            if msg.get("id") == req_id:
                if "error" in msg:
                    raise RuntimeError(f"CDP error for {method}: {msg['error']}")
                return msg.get("result", {})

    def evaluate(self, expression: str):
        res = self.call(
            "Runtime.evaluate",
            {
                "expression": expression,
                "awaitPromise": True,
                "returnByValue": True,
            },
        )
        if "exceptionDetails" in res:
            raise RuntimeError(f"JS exception: {res['exceptionDetails']}")
        return res.get("result", {}).get("value")

    def navigate(self, url: str) -> None:
        self.call("Page.enable")
        self.call("Runtime.enable")
        self.call("Page.navigate", {"url": url})
        for _ in range(50):
            if self.evaluate("document.readyState") == "complete":
                time.sleep(0.25)
                return
            time.sleep(0.1)
        raise TimeoutError(f"Timed out waiting for navigation to {url}")

    def set_viewport(self, width: int, height: int = 800) -> None:
        self.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": width < 600},
        )
        time.sleep(0.08)


class HoldItE2ETestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory()
        cls._chrome_dir = tempfile.mkdtemp(prefix="holdit-chrome-")
        cls._db_path = Path(cls._tmpdir.name) / "e2e_holdit.db"
        cls.server = create_app_server("127.0.0.1", 0, cls._db_path)
        cls.port = cls.server.server_address[1]
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls._thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls._thread.start()

        ext_dir = str((PROJECT_ROOT / "extension").resolve())
        chrome_bin = _find_chrome_binary()
        cls.chrome_proc = subprocess.Popen(
            [
                chrome_bin,
                "--headless=new",
                "--disable-gpu",
                "--disable-dev-shm-usage",
                f"--user-data-dir={cls._chrome_dir}",
                "--remote-debugging-port=0",
                f"--disable-extensions-except={ext_dir}",
                f"--load-extension={ext_dir}",
                "about:blank",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        cls.cdp_port = None
        deadline = time.time() + 10
        while time.time() < deadline:
            line = cls.chrome_proc.stderr.readline().decode("utf-8", "ignore")
            m = re.search(r"ws://127\.0\.0\.1:(\d+)/", line)
            if m:
                cls.cdp_port = int(m.group(1))
                break
        if cls.cdp_port is None:
            raise RuntimeError("Failed to read Chrome CDP port")

        time.sleep(1.0)
        cls.targets = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{cls.cdp_port}/json/list").read())
        page_target = next(t for t in cls.targets if t.get("type") == "page")
        cls.page = SimpleCDPClient(page_target["webSocketDebuggerUrl"])
        cls.console_errors: list[str] = []

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.page.close()
        except Exception:
            pass
        try:
            cls.chrome_proc.terminate()
            cls.chrome_proc.wait(timeout=5)
        except Exception:
            cls.chrome_proc.kill()
        cls.server.shutdown()
        cls.server.server_close()
        cls._tmpdir.cleanup()
        shutil.rmtree(cls._chrome_dir, ignore_errors=True)

    def test_01_landing_promo_page_responsive_a11y_and_motion(self) -> None:
        self.page.set_viewport(1280, 800)
        self.page.navigate(f"{self.base_url}/index.html")

        # Промо-страница (index.html) — вертикальный ролик 1080×1920, а не старый лендинг.
        promo = self.page.evaluate(
            """(() => {
              const stage = document.getElementById('stage-window');
              const solution = document.getElementById('solution-title');
              return {
                title: document.title,
                hasStage: Boolean(stage),
                stageLabel: stage ? stage.getAttribute('aria-label') : '',
                hasTyping: Boolean(document.getElementById('typing-line')),
                hasDevice: Boolean(document.getElementById('device-scene')),
                hasSolution: Boolean(solution),
                solutionText: solution ? solution.textContent.trim() : ''
              };
            })()"""
        )
        self.assertIn("HoldIt", promo["title"])
        self.assertTrue(promo["hasStage"], "Промо-страница должна содержать #stage-window")
        self.assertIn("промо", (promo["stageLabel"] or "").lower())
        self.assertTrue(promo["hasTyping"])
        self.assertTrue(promo["hasDevice"])
        self.assertTrue(promo["hasSolution"])
        self.assertTrue(promo["solutionText"], "Заголовок решения должен быть заполнен")

        # T-02: нет горизонтальной прокрутки на шести ширинах
        for width in VIEWPORT_WIDTHS:
            self.page.set_viewport(width, 800)
            overflow = self.page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
            self.assertLessEqual(overflow, 0, f"Horizontal overflow on index.html at {width}px: {overflow}")

        # T-04: prefers-reduced-motion — статичный, но видимый кадр
        self.page.call(
            "Emulation.setEmulatedMedia",
            {"media": "screen", "features": [{"name": "prefers-reduced-motion", "value": "reduce"}]},
        )
        self.page.navigate(f"{self.base_url}/index.html")
        reduced = self.page.evaluate(
            """(() => {
              const el = document.getElementById('solution-title');
              const style = getComputedStyle(el);
              return {
                media: window.matchMedia('(prefers-reduced-motion: reduce)').matches,
                visible: style.visibility === 'visible' && Number(style.opacity) > 0.9
              };
            })()"""
        )
        self.assertTrue(reduced["media"])
        self.assertTrue(reduced["visible"], "При reduced-motion ключевой кадр должен быть виден без анимации")
        self.page.call("Emulation.setEmulatedMedia", {"media": "screen", "features": []})
        self.page.set_viewport(1280, 800)

    def test_02_webapp_cleaner_xss_font_search_export_and_offline_sync(self) -> None:
        self.page.set_viewport(1280, 800)
        self.page.navigate(f"{self.base_url}/app/index.html")
        # Reset IndexedDB before test
        self.page.evaluate(
            """new Promise((resolve, reject) => {
              const req = indexedDB.deleteDatabase('holdit_db');
              req.onsuccess = () => resolve(true);
              req.onerror = () => reject(req.error);
              req.onblocked = () => resolve(true);
            })"""
        )
        self.page.navigate(f"{self.base_url}/app/index.html")

        # T-02 & T-03: Responsive across 6 widths + tab ARIA attributes
        tab_aria = self.page.evaluate(
            """Array.from(document.querySelectorAll('.filter-tab')).map((el) => ({
              id: el.id,
              role: el.getAttribute('role'),
              controls: el.getAttribute('aria-controls')
            }))"""
        )
        self.assertEqual(len(tab_aria), 4)
        for item in tab_aria:
            self.assertTrue(item["id"])
            self.assertEqual(item["role"], "tab")
            self.assertEqual(item["controls"], "article-list")

        for width in VIEWPORT_WIDTHS:
            self.page.set_viewport(width, 800)
            overflow = self.page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
            self.assertLessEqual(overflow, 0, f"Horizontal overflow on app/index.html at {width}px: {overflow}")
        self.page.set_viewport(1280, 800)

        # T-05 & T-11: Save noisy HTML with XSS payload & .header.card.reading preservation
        save_res = self.page.evaluate(
            """(async () => {
              document.getElementById('input-url').value = 'https://example.org/e2e-clean';
              document.getElementById('input-title').value = '';
              document.getElementById('input-tags').value = 'e2e, security';
              document.getElementById('input-html').value = `
                <html><head><title>E2E Clean Title</title></head><body>
                  <nav>Nav Noise</nav>
                  <form><input value="form-val"><button>Form Noise</button></form>
                  <div class="ad-banner">Ad Banner Noise</div>
                  <div class="subscribe-box">Subscribe Noise</div>
                  <article>
                    <div class="header card reading">
                      <p>Preserved reader paragraph alpha.</p>
                      <p>Second reader paragraph beta.</p>
                    </div>
                    <script>window.__holditXss = true;</script>
                    <img src="x" onerror="window.__holditXss = true">
                  </article>
                </body></html>`;
              document.getElementById('save-submit').click();
              await new Promise((r) => setTimeout(r, 350));
              return {
                xss: Boolean(window.__holditXss),
                title: document.getElementById('reader-title').textContent,
                bodyText: document.getElementById('reader-body').textContent,
                hasScriptOrImg: document.getElementById('reader-body').querySelectorAll('script, img').length
              };
            })()"""
        )
        self.assertFalse(save_res["xss"])
        self.assertEqual(save_res["hasScriptOrImg"], 0)
        self.assertEqual(save_res["title"], "E2E Clean Title")
        self.assertIn("Preserved reader paragraph alpha.", save_res["bodyText"])
        self.assertNotIn("Ad Banner Noise", save_res["bodyText"])
        self.assertNotIn("Form Noise", save_res["bodyText"])

        # T-07: Reader font size 13..22px clamp
        font_res = self.page.evaluate(
            """(() => {
              for (let i = 0; i < 6; i++) document.getElementById('font-smaller').click();
              const minFont = document.getElementById('reader-body').style.getPropertyValue('--reader-font-size');
              for (let i = 0; i < 12; i++) document.getElementById('font-larger').click();
              const maxFont = document.getElementById('reader-body').style.getPropertyValue('--reader-font-size');
              return { minFont, maxFont };
            })()"""
        )
        self.assertEqual(font_res["minFont"], "13px")
        self.assertEqual(font_res["maxFont"], "22px")

        # T-10: Highlight + Markdown export helper
        hl_export = self.page.evaluate(
            """(async () => {
              document.getElementById('highlight-quote').value = 'Preserved reader paragraph alpha.';
              document.getElementById('highlight-note').value = 'Важный вывод';
              document.querySelector('#highlight-form button[type="submit"]').click();
              await new Promise((r) => setTimeout(r, 300));
              const { buildMarkdownExport } = await import('./cleaner.js');
              const md = buildMarkdownExport({
                title: document.getElementById('reader-title').textContent,
                url: document.getElementById('reader-link').href,
                content_type: 'article',
                reading_minutes: 1,
                tags: ['e2e'],
                cleaned_text: 'Preserved reader paragraph alpha.',
                highlights: [{ quote: 'Preserved reader paragraph alpha.', note: 'Важный вывод' }]
              });
              return {
                hlCount: document.querySelectorAll('#highlights-list li').length,
                md
              };
            })()"""
        )
        self.assertEqual(hl_export["hlCount"], 1)
        self.assertIn("## Выделения и заметки", hl_export["md"])
        self.assertIn("Важный вывод", hl_export["md"])

        # T-09: Seed demo articles and measure live search (< 200 ms)
        search_res = self.page.evaluate(
            """(async () => {
              document.getElementById('seed-demo').click();
              await new Promise((r) => setTimeout(r, 450));
              const inp = document.getElementById('search-input');
              inp.value = 'IndexedDB';
              inp.dispatchEvent(new Event('input', { bubbles: true }));
              return {
                metrics: document.getElementById('search-metrics').textContent,
                cards: document.querySelectorAll('.article-card').length
              };
            })()"""
        )
        self.assertGreaterEqual(search_res["cards"], 1)
        m = re.search(r"(\d+(?:\.\d+)?)\s*мс", search_res["metrics"])
        self.assertIsNotNone(m, f"Expected timing in metrics: {search_res['metrics']}")
        self.assertLess(float(m.group(1)), 200.0)
        # Clear search filter
        self.page.evaluate(
            """(() => {
              const inp = document.getElementById('search-input');
              inp.value = '';
              inp.dispatchEvent(new Event('input', { bubbles: true }));
            })()"""
        )

        # T-08 (Part A): Offline article + highlight + online resync
        offline_sync = self.page.evaluate(
            """(async () => {
              document.getElementById('toggle-offline').click();
              await new Promise((r) => setTimeout(r, 150));
              document.getElementById('input-url').value = 'https://example.org/offline-article';
              document.getElementById('input-title').value = 'Offline Sync Article';
              document.getElementById('input-html').value = '<p>Offline body paragraph.</p>';
              document.getElementById('save-submit').click();
              await new Promise((r) => setTimeout(r, 300));
              document.getElementById('highlight-quote').value = 'Offline body paragraph.';
              document.getElementById('highlight-note').value = 'Offline note';
              document.querySelector('#highlight-form button[type="submit"]').click();
              await new Promise((r) => setTimeout(r, 300));
              const badgeOffline = document.getElementById('sync-status').textContent;
              document.getElementById('toggle-offline').click();
              await new Promise((r) => setTimeout(r, 500));
              const badgeOnline = document.getElementById('sync-status').textContent;
              const pill = document.getElementById('reader-sync-pill').textContent;
              return { badgeOffline, badgeOnline, pill };
            })()"""
        )
        self.assertIn("Офлайн (в очереди: 2)", offline_sync["badgeOffline"])
        self.assertEqual(offline_sync["badgeOnline"], "Онлайн")
        self.assertEqual(offline_sync["pill"], "синхронизировано")

        # T-08 (Part B - R2-CODE-01): Create article offline, add highlight, delete offline -> must NOT resurrect!
        ghost_res = self.page.evaluate(
            """(async () => {
              const { getSyncQueue } = await import('./db.js');
              document.getElementById('toggle-offline').click();
              await new Promise((r) => setTimeout(r, 150));
              document.getElementById('input-url').value = 'https://example.org/ghost-article';
              document.getElementById('input-title').value = 'Ghost Article';
              document.getElementById('input-html').value = '<p>Should never resurrect.</p>';
              document.getElementById('save-submit').click();
              await new Promise((r) => setTimeout(r, 300));
              document.getElementById('highlight-quote').value = 'Should never resurrect.';
              document.querySelector('#highlight-form button[type="submit"]').click();
              await new Promise((r) => setTimeout(r, 250));
              document.getElementById('delete-article').click();
              await new Promise((r) => setTimeout(r, 300));
              const queueAfterDelete = await getSyncQueue();
              document.getElementById('toggle-offline').click();
              await new Promise((r) => setTimeout(r, 450));
              const titlesAfterOnline = Array.from(document.querySelectorAll('.article-card strong')).map((el) => el.textContent);
              return {
                queueLen: queueAfterDelete.length,
                ghostPresentInDom: titlesAfterOnline.includes('Ghost Article')
              };
            })()"""
        )
        self.assertEqual(ghost_res["queueLen"], 0, "sync_queue must drop create_article and add_highlight on offline delete")
        self.assertFalse(ghost_res["ghostPresentInDom"], "Deleted offline article must not reappear online")

        server_articles = httpx.get(f"{self.base_url}/api/articles", timeout=5.0).json()["items"]
        self.assertFalse(any(a["title"] == "Ghost Article" for a in server_articles))

        # T-08 (Part C - R2-CODE-01 & 422): 422 does not enqueue, and orphaned add_highlight is cleaned
        orphan_res = self.page.evaluate(
            """(async () => {
              const { enqueueSyncOp, getSyncQueue } = await import('./db.js');
              document.getElementById('input-url').value = 'javascript:alert(1)';
              document.getElementById('input-html').value = '<p>Invalid URL</p>';
              document.getElementById('save-submit').click();
              await new Promise((r) => setTimeout(r, 200));
              const feedbackErr = document.getElementById('form-feedback').classList.contains('is-error');
              await enqueueSyncOp({
                op: 'add_highlight',
                article_id: null,
                client_id: 'missing-client-id',
                payload: { quote: 'Orphan', note: '', color: 'coral' }
              });
              document.getElementById('sync-now').click();
              await new Promise((r) => setTimeout(r, 400));
              const qAfter = await getSyncQueue();
              return { feedbackErr, qLen: qAfter.length };
            })()"""
        )
        self.assertTrue(orphan_res["feedbackErr"])
        self.assertEqual(orphan_res["qLen"], 0)

    def _clipper_api(self) -> httpx.Client:
        """Run real JWT routes on the clipper origin, with a temporary SQLite DB."""
        with socket.socket() as check:
            check.bind(("127.0.0.1", 8000))
        db_file = Path(self._tmpdir.name) / "clipper.db"
        proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "api_fastapi.app.main:app",
             "--host", "127.0.0.1", "--port", "8000", "--log-level", "warning"],
            cwd=PROJECT_ROOT,
            env=dict(os.environ, HOLDIT_DATABASE_URL="sqlite:///" + db_file.as_posix(),
                     HOLDIT_JWT_SECRET=secrets.token_urlsafe(32)),
        )
        self.addCleanup(proc.wait, timeout=10)
        self.addCleanup(proc.terminate)
        api = httpx.Client(base_url="http://127.0.0.1:8000/api/", trust_env=False, timeout=5)
        self.addCleanup(api.close)
        for _ in range(150):
            self.assertIsNone(proc.poll(), "Temporary FastAPI server failed to start")
            try:
                if api.get("health").json().get("db") == "sqlite":
                    return api
            except httpx.TransportError:
                pass
            time.sleep(0.1)
        self.fail("FastAPI startup timed out")

    def test_03_clipper_340px_and_mv3_service_worker(self) -> None:
        # Validate the installed MV3 popup, not a standalone copy over HTTP.
        manifest = json.loads((PROJECT_ROOT / "extension/manifest.json").read_text(encoding="utf8"))
        self.assertEqual(manifest["background"]["service_worker"], "background.js")
        for permission in ("alarms", "storage", "scripting"):
            self.assertIn(permission, manifest["permissions"])
        targets = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{self.cdp_port}/json/list").read())
        workers = [t for t in targets if t.get("type") == "service_worker"
                   and t.get("url", "").endswith("/background.js")]
        self.assertTrue(workers, "An unpacked extension must be loaded")
        self.page.set_viewport(340, 600)
        for worker in workers:
            self.page.navigate(worker["url"].rsplit("/", 1)[0] + "/popup.html")
            if self.page.evaluate("document.title === 'HoldIt Clipper'"):
                break
        else:
            self.fail(f"Cannot open HoldIt Clipper: {self.page.evaluate('document.title')}")
        api = self._clipper_api()
        credentials = {"email": "mv3@example.org", "password": secrets.token_urlsafe(18)}
        account = api.post("auth/register", json=credentials)
        self.assertEqual(account.status_code, 201)
        api.headers["Authorization"] = "Bearer " + account.json()["token"]

        self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth - innerWidth"), 0)
        # Only the independent reader above uses the registration token. The
        # service worker obtains its own session through the actual login form.
        result = self.page.evaluate(
            """(async (credentials) => {
              const el = id => document.getElementById(id);
              async function click(id) {
                el(id).click();
                for (let i=0; i<150; i++) {
                  if (!el(id).disabled) return;
                  await new Promise(resolve => setTimeout(resolve, 40));
                }
                throw Error("Popup action timed out: " + id);
              }
              el('email').value = credentials.email;
              el('password').value = credentials.password;
              await click('login');
              const user = el('who').textContent;
              el('clip-title').value = 'MV3 Service Worker Clip';
              el('clip-url').value = 'javascript:invalid';
              el('clip-content').value = 'Test delivery';
              await click('save-btn');
              const invalid = el('popup-status').textContent;
              const rejected = el('queue-count').textContent;
              el('clip-url').value = 'https://example.org/mv3-sw';
              await click('save-btn');
              const saved = el('popup-status').textContent;
              const state = await chrome.runtime.sendMessage({type:'STATUS'});
              const key = 'holdit-v2-queue:' + state.owner;
              const draft = {client_id:'mv3-sw-e2e-001', title:'Second clip',
                  url:'https://example.org/offline', content:'Delayed delivery', tags:[]};
              await chrome.storage.local.set({[key]: [draft]});
              const send = () => chrome.runtime.sendMessage({type:'FLUSH', owner:state.owner});
              await Promise.all([send(), send()]);
              return {user, invalid, rejected, saved,
                remaining: (await chrome.storage.local.get(key))[key].length,
                overflow: document.documentElement.scrollWidth - innerWidth};
            })(""" + json.dumps(credentials) + ")"
        )
        self.assertEqual(result["user"], credentials["email"])
        self.assertIn("422", result["invalid"])
        self.assertEqual(result["rejected"], "Очередь: 0")
        self.assertIn("Сохранено на сервер", result["saved"])
        self.assertEqual(result["remaining"], 0)
        self.assertLessEqual(result["overflow"], 0)
        items = api.get("articles").json()["items"]
        self.assertEqual(len(items), 2)
        self.assertEqual({a["title"] for a in items}, {"MV3 Service Worker Clip", "Second clip"})
        self.assertEqual(sum(a["client_id"] == "mv3-sw-e2e-001" for a in items), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
