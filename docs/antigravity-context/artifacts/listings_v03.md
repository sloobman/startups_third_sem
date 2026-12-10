# Листинги v0.3 (готовые блоки)

## Листинг 3.1

Листинг 3.1 – Установка Service Worker и офлайн-оболочка в файле app/sw.js {21–50}

```
  21 self.addEventListener("install", (event) => {
  22   event.waitUntil(
  23     caches
  24       .open(CACHE_VERSION)
  25       .then((cache) => cache.addAll(SHELL_ASSETS))
  26       .then(() => self.skipWaiting())
  27   );
  28 });
  29 
  30 self.addEventListener("activate", (event) => {
  31   event.waitUntil(
  32     caches
  33       .keys()
  34       .then((keys) => Promise.all(keys.filter((key) => key !== CACHE_VERSION).map((key) => caches.delete(key))))
  35       .then(() => self.clients.claim())
  36   );
  37 });
  38 
  39 async function staleWhileRevalidate(request) {
  40   const cache = await caches.open(CACHE_VERSION);
  41   const cached = await cache.match(request);
  42   const network = fetch(request)
  43     .then((response) => {
  44       if (response.ok) cache.put(request, response.clone());
  45       return response;
  46     })
  47     .catch(() => null);
  48   return cached || (await network) || Response.error();
  49 }
  50 
```

## Листинг 3.2

Листинг 3.2 – Клиентская очистка HTML-разметки в файле app/cleaner.js {7–45}

```
   7 const NOISE_TAGS = "script, style, noscript, svg, iframe, nav, footer, aside, form";
   8 // role-based and domain-specific containers leaked by real sites (QA-DEF-04):
   9 // Wikipedia language panels, infoboxes, docs navigation, breadcrumbs, share bars.
  10 const NOISE_ROLES = "navigation, banner, contentinfo, complementary, search, menu, menubar, dialog, alertdialog";
  11 const NOISE_SELECTORS = [
  12   "[role='navigation']",
  13   "[role='banner']",
  14   "[role='contentinfo']",
  15   "[role='complementary']",
  16   "[role='search']",
  17   "[role='menu']",
  18   "[role='menubar']",
  19   "[aria-hidden='true']",
  20   ".infobox",
  21   "table.infobox",
  22   ".navbox",
  23   "#p-lang",
  24   ".vector-menu",
  25   ".vector-toc",
  26   ".language-list",
  27   ".lang-list",
  28   ".breadcrumb",
  29   ".breadcrumbs",
  30   ".share-bar",
  31   ".social-share",
  32   ".sphinxsidebar",
  33   ".sphinxsidebarwrapper",
  34   "[class*='related-posts']"
  35 ].join(", ");
  36 const NOISE_RE =
  37   /(?:^|[-\s_])(ad|ads|banner|cookie|popup|promo|sidebar|subscribe|infobox|navbox|lang|languages|breadcrumb|related|share|social|toc)(?:$|[-\s_])/i;
  38 
  39 export function cleanArticleInput(rawInput, fallbackTitle = "") {
  40   const input = String(rawInput || "").trim();
  41   if (!input) {
  42     return { title: fallbackTitle.trim(), cleanedText: "", wordCount: 0, readingMinutes: 1 };
  43   }
  44 
  45   let extractedTitle = "";
```

## Листинг 3.3

Листинг 3.3 – Обработка очереди синхронизации в файле app/app.js {327–360}

```
 327 async function drainSyncQueue() {
 328   const queue = await getSyncQueue();
 329   const createdIdByClientId = new Map();
 330   let retryLater = false;
 331   for (const task of queue) {
 332     if (retryLater) break;
 333     try {
 334       if (task.op === "create_article") {
 335         const created = await fetchJson("/api/articles", {
 336           method: "POST",
 337           body: JSON.stringify(task.payload)
 338         });
 339         const createdClientId = created.client_id || task.payload?.client_id;
 340         if (createdClientId) {
 341           createdIdByClientId.set(createdClientId, created.id);
 342         }
 343         await putLocalArticle({ ...created, local_key: createdClientId || `srv-${created.id}`, sync_status: "synced" });
 344         await removeQueueItem(task.queue_id);
 345       } else if (task.op === "add_highlight") {
 346         let serverId = task.article_id || (task.client_id ? createdIdByClientId.get(task.client_id) : null);
 347         if (!serverId && task.client_id) {
 348           const all = await fetchJson("/api/articles?limit=200");
 349           const match = (all.items || []).find((a) => a.client_id === task.client_id);
 350           serverId = match?.id;
 351         }
 352         if (serverId) {
 353           await fetchJson(`/api/articles/${serverId}/highlights`, {
 354             method: "POST",
 355             body: JSON.stringify(task.payload)
 356           });
 357           await removeQueueItem(task.queue_id);
 358         } else {
 359           const remainingQueue = await getSyncQueue();
 360           const hasPendingCreate = Boolean(
```

## Листинг 3.4

Листинг 3.4 – Отправка материала и обработка очереди в файле extension/popup.js {102–140}

```
 102   async function flushQueue() {
 103     const queue = await readQueue();
 104     if (!queue.length) {
 105       setStatus("Очередь пуста.");
 106       return;
 107     }
 108     const remaining = [];
 109     let syncedCount = 0;
 110     let droppedCount = 0;
 111     let retryCount = 0;
 112     for (const item of queue) {
 113       try {
 114         await sendPayload(item);
 115         syncedCount += 1;
 116       } catch (err) {
 117         if (isTransient(err)) {
 118           // 429/5xx/network must never drop the clip: keep it for the background retry.
 119           remaining.push({ ...item, attempts: Number(item.attempts || 0) + 1 });
 120           retryCount += 1;
 121         } else {
 122           droppedCount += 1;
 123         }
 124       }
 125     }
 126     await writeQueue(remaining);
 127     if (remaining.length) {
 128       triggerBackgroundFlush();
 129       setStatus(
 130         `Отправлено: ${syncedCount}, ждут повтора: ${retryCount}, отклонено (4xx): ${droppedCount}.`,
 131         "queued"
 132       );
 133     } else if (droppedCount > 0) {
 134       setStatus(`Синхронизировано: ${syncedCount}, отклонено (4xx): ${droppedCount}.`, "error");
 135     } else {
 136       setStatus(`Синхронизировано записей из очереди: ${syncedCount}.`);
 137     }
 138   }
 139 
 140   async function inspectActiveTab() {
```

## Листинг 3.5

Листинг 3.5 – Закрытие соединений SQLite и идемпотентное выделение в файле api/server.py {75–95, 357–383}

```
  75     def _db(self) -> Iterator[sqlite3.Connection]:
  76         """Open a connection, commit on success, roll back on error and always close it.
  77 
  78         sqlite3.Connection used as a context manager only commits/rolls back; it does not
  79         close the handle. Leaving handles open keeps the database file locked on Windows
  80         and breaks cleanup of temporary databases (QA-DEF-01).
  81         """
  82         conn = self._connect()
  83         try:
  84             yield conn
  85             conn.commit()
  86         except BaseException:
  87             conn.rollback()
  88             raise
  89         finally:
  90             conn.close()
  91 
  92     def _init_db(self) -> None:
  93         schema = SCHEMA_PATH.read_text(encoding="utf-8")
  94         with self._lock:
  95             with self._db() as conn:
 357     def add_highlight(
 358         self, article_id: int, payload: dict[str, Any]
 359     ) -> tuple[dict[str, Any], bool] | None:
 360         """Insert a highlight idempotently.
 361 
 362         client_id is mandatory: a repeated request with the same client_id returns the
 363         stored highlight instead of creating a duplicate (QA-DEF-03).
 364         """
 365         quote = str(payload.get("quote") or "").strip()
 366         if not quote:
 367             raise ValueError("Поле quote не может быть пустым.")
 368         note = str(payload.get("note") or "").strip()
 369         color = str(payload.get("color") or "coral").strip().lower()
 370         if color not in ALLOWED_COLORS:
 371             raise ValueError("Недопустимый цвет выделения; ожидается coral, amber или mint.")
 372 
 373         client_id = payload.get("client_id")
 374         client_id = str(client_id).strip() if client_id is not None else ""
 375         if not client_id:
 376             raise ValueError("Поле client_id обязательно для идемпотентного сохранения выделения.")
 377 
 378         now = utc_now_iso()
 379 
 380         with self._lock:
 381             with self._db() as conn:
 382                 conn.execute("BEGIN IMMEDIATE")
 383                 article = conn.execute("SELECT id FROM articles WHERE id = ?", (article_id,)).fetchone()
```
