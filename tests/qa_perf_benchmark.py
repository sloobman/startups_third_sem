"""Performance & concurrency benchmark for HoldIt API (100 / 1,000 / 10,000 articles) and Chrome client.

Usage (from repository root):
    python tests/qa_perf_benchmark.py
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
import gc
import json
import os
from pathlib import Path
import platform
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

import httpx

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUT_JSON = PROJECT_ROOT / "docs" / "testing" / "qa_perf_results.json"

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from api.server import HoldItRepository, create_app_server
from tests.e2e_browser import SimpleCDPClient

ORIG_CONNECT = HoldItRepository._connect


@contextmanager
def _managed_connect(self):
    conn = ORIG_CONNECT(self)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


HoldItRepository._connect = _managed_connect  # type: ignore[method-assign]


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


def get_hardware_metadata(chrome_version: str) -> dict:
    cpu_name = platform.processor() or "unknown"
    ram_gb = None
    cores = os.cpu_count()
    if platform.system() == "Windows":
        try:
            out = subprocess.check_output(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "(Get-CimInstance Win32_Processor | Select-Object -First 1 -ExpandProperty Name) + '|' + "
                    "[string](Get-CimInstance Win32_Processor | Select-Object -First 1 -ExpandProperty NumberOfCores) + '|' + "
                    "[string][math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB, 1)",
                ],
                text=True,
                timeout=8,
            ).strip()
            parts = out.split("|")
            if len(parts) == 3:
                cpu_name = parts[0].strip()
                cores = int(parts[1])
                ram_gb = float(parts[2].replace(",", "."))
        except Exception:
            pass
    return {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "os": f"{platform.system()} {platform.release()} ({platform.version()})",
        "arch": platform.machine(),
        "cpu": cpu_name,
        "physical_cores": cores,
        "logical_processors": os.cpu_count(),
        "ram_gb": ram_gb,
        "python_version": platform.python_version(),
        "chrome_version": chrome_version,
    }


def percentile(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(round((p / 100.0) * (len(s) - 1)))))
    return round(s[idx], 2)


def seed_db(server, count: int) -> None:
    """Seed SQLite directly with `count` realistic articles and highlights."""
    body_template = (
        "Индексация локальной библиотеки и проверка производительности поиска при росте числа сохранённых публикаций. "
        "Статья номер {i} содержит сведения о синхронизации IndexedDB, санитайзинге разметки и хранении снимков."
    )
    with server.RequestHandlerClass.repo._connect() as conn:
        rows = []
        for i in range(1, count + 1):
            tag_list = ["offline", "indexeddb"] if i % 5 == 0 else ["research", "python"]
            text = body_template.format(i=i)
            if i % 50 == 0:
                text += " Ключевой маркер benchmark-needle для точного поиска."
            rows.append((
                f"bench-cli-{i}",
                f"https://example.org/articles/{i}",
                f"Тестовый материал № {i}: архитектура хранения",
                "article",
                text,
                text[:120],
                json.dumps(tag_list, ensure_ascii=False),
                24,
                1,
                0,
                "2026-12-01T10:00:00+00:00",
                "2026-12-01T10:00:00+00:00",
            ))
        conn.executemany(
            """
            INSERT INTO articles (
                client_id, url, title, content_type, cleaned_text, summary,
                tags_json, word_count, reading_minutes, is_archived, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        hl_rows = []
        for i in range(1, count + 1, 2):
            hl_rows.append((i, f"Цитата из статьи {i}", "Заметка для поиска" if i % 20 == 1 else "", "coral", "2026-12-01T10:00:00+00:00"))
        conn.executemany(
            "INSERT INTO highlights (article_id, quote, note, color, created_at) VALUES (?, ?, ?, ?, ?)",
            hl_rows,
        )


def measure_http(base_url: str, method: str, path: str, runs: int = 7, json_body=None) -> dict:
    latencies: list[float] = []
    last_status = 0
    last_len = 0
    for idx in range(runs):
        body = dict(json_body) if isinstance(json_body, dict) else json_body
        if isinstance(body, dict) and "client_id" in body:
            body["client_id"] = f"{body['client_id']}-{idx}"
        t0 = time.perf_counter()
        if method == "GET":
            res = httpx.get(f"{base_url}{path}", timeout=30.0)
        elif method == "POST":
            res = httpx.post(f"{base_url}{path}", json=body, timeout=30.0)
        elif method == "PATCH":
            res = httpx.patch(f"{base_url}{path}", json=body, timeout=30.0)
        else:
            raise ValueError(method)
        dt = (time.perf_counter() - t0) * 1000.0
        latencies.append(dt)
        last_status = res.status_code
        last_len = len(res.content)
    return {
        "status": last_status,
        "bytes": last_len,
        "runs": runs,
        "concurrency": 1,
        "min_ms": round(min(latencies), 2),
        "median_ms": round(statistics.median(latencies), 2),
        "p95_ms": percentile(latencies, 95),
        "max_ms": round(max(latencies), 2),
    }


def measure_concurrent_get(base_url: str, path: str, total_requests: int = 12, workers: int = 4) -> dict:
    def _one(_idx: int) -> tuple[int, float]:
        t0 = time.perf_counter()
        res = httpx.get(f"{base_url}{path}", timeout=30.0)
        return res.status_code, (time.perf_counter() - t0) * 1000.0

    t_wall0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        outcomes = list(pool.map(_one, range(total_requests)))
    wall_ms = round((time.perf_counter() - t_wall0) * 1000.0, 2)
    latencies = [dt for _, dt in outcomes]
    statuses = sorted({code for code, _ in outcomes})
    return {
        "statuses": statuses,
        "requests": total_requests,
        "concurrency": workers,
        "wall_ms": wall_ms,
        "median_ms": round(statistics.median(latencies), 2),
        "p95_ms": percentile(latencies, 95),
        "max_ms": round(max(latencies), 2),
    }


def main() -> None:
    chrome_bin = find_chrome_binary()
    chrome_dir = tempfile.mkdtemp(prefix="holdit-qa-perf-")
    chrome_proc = subprocess.Popen(
        [
            chrome_bin,
            "--headless=new",
            "--no-sandbox",
            "--disable-gpu",
            f"--user-data-dir={chrome_dir}",
            "--remote-debugging-port=0",
            "about:blank",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    cdp_port = None
    deadline = time.time() + 10
    while time.time() < deadline:
        line = chrome_proc.stderr.readline().decode("utf-8", "ignore")
        m = re.search(r"ws://127\.0\.0\.1:(\d+)/", line)
        if m:
            cdp_port = int(m.group(1))
            break
    if cdp_port is None:
        raise RuntimeError("Failed to start Chrome CDP")
    time.sleep(0.8)
    targets = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{cdp_port}/json/list").read())
    page_target = next(t for t in targets if t.get("type") == "page")
    page = SimpleCDPClient(page_target["webSocketDebuggerUrl"], timeout=30.0)

    ver_info = page.call("Browser.getVersion") or {}
    chrome_ver = ver_info.get("product", "Chrome")

    results: dict = {
        "metadata": {
            **get_hardware_metadata(chrome_ver),
            "volumes_tested": [100, 1000, 10000],
            "sequential_runs": {"100": 35, "1000": 35, "10000": 25, "total": 95},
            "concurrent_runs_per_volume": {"concurrency": 4, "requests_per_route": 12, "routes": 2, "total_per_volume": 24},
        },
        "benchmarks": {},
    }

    try:
        for count in (100, 1000, 10000):
            tmpdir = tempfile.TemporaryDirectory()
            db_path = Path(tmpdir.name) / f"perf_{count}.db"
            server = create_app_server("127.0.0.1", 0, db_path)
            seed_db(server, count)
            port = server.server_address[1]
            base_url = f"http://127.0.0.1:{port}"
            th = threading.Thread(target=server.serve_forever, daemon=True)
            th.start()

            runs = 5 if count == 10000 else 7
            api_metrics = {
                "get_list_all": measure_http(base_url, "GET", "/api/articles", runs=runs),
                "get_search_q": measure_http(base_url, "GET", "/api/articles?q=benchmark-needle", runs=runs),
                "get_single_id": measure_http(base_url, "GET", "/api/articles/1", runs=runs),
                "post_create": measure_http(
                    base_url,
                    "POST",
                    "/api/articles",
                    runs=runs,
                    json_body={
                        "client_id": f"perf-new-{count}",
                        "url": "https://example.org/new-bench",
                        "raw_html": "<article><h1>Bench Post</h1><p>Clean paragraph.</p></article>",
                    },
                ),
                "patch_archive": measure_http(base_url, "PATCH", "/api/articles/1", runs=runs, json_body={"is_archived": True}),
            }

            concurrent_metrics = {
                "concurrent_get_list_all": measure_concurrent_get(base_url, "/api/articles", total_requests=12, workers=4),
                "concurrent_get_search_q": measure_concurrent_get(base_url, "/api/articles?q=benchmark-needle", total_requests=12, workers=4),
            }

            page.set_viewport(1280, 800)
            t_nav0 = time.perf_counter()
            page.navigate(f"{base_url}/app/index.html")
            for _ in range(100):
                cards_n = page.evaluate("document.querySelectorAll('.article-card').length")
                if cards_n >= count:
                    break
                time.sleep(0.05)
            initial_load_ms = round((time.perf_counter() - t_nav0) * 1000.0, 2)

            client_search = page.evaluate(
                """(() => {
                  const inp = document.getElementById('search-input');
                  const times = [];
                  for (const q of ['benchmark-needle', 'IndexedDB', 'Заметка', 'benchmark-needle']) {
                    const t0 = performance.now();
                    inp.value = q;
                    inp.dispatchEvent(new Event('input', { bubbles: true }));
                    const dt = performance.now() - t0;
                    times.push({ q, total_render_ms: Number(dt.toFixed(2)), metrics: document.getElementById('search-metrics').textContent });
                  }
                  inp.value = '';
                  const tReset0 = performance.now();
                  inp.dispatchEvent(new Event('input', { bubbles: true }));
                  const resetMs = Number((performance.now() - tReset0).toFixed(2));
                  return { times, reset_full_render_ms: resetMs };
                })()"""
            )

            results["benchmarks"][str(count)] = {
                "api": api_metrics,
                "concurrent_api": concurrent_metrics,
                "browser": {
                    "initial_load_and_render_ms": initial_load_ms,
                    "cards_rendered": page.evaluate("document.querySelectorAll('.article-card').length"),
                    "search_runs": client_search["times"],
                    "reset_full_render_ms": client_search["reset_full_render_ms"],
                },
            }

            server.shutdown()
            server.server_close()
            gc.collect()
            tmpdir.cleanup()
            print(f"Completed benchmark for {count} articles (seq={runs}x5, conc=4x12x2)")
    finally:
        page.close()
        chrome_proc.terminate()
        chrome_proc.wait(timeout=5)
        shutil.rmtree(chrome_dir, ignore_errors=True)

    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Saved {OUT_JSON}")


if __name__ == "__main__":
    main()
