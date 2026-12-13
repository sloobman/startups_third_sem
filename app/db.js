/**
 * IndexedDB offline-first persistence layer for HoldIt Web Library.
 * Stores articles and queued mutations for offline reading and later sync.
 */

import { namespace } from "./account.js";
const DB_NAME = "holdit_v2:" + namespace;
const DB_VERSION = 1;
const STORE_ARTICLES = "articles";
const STORE_QUEUE = "sync_queue";

function openHoldItDb() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, DB_VERSION);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains(STORE_ARTICLES)) {
        db.createObjectStore(STORE_ARTICLES, { keyPath: "local_key" });
      }
      if (!db.objectStoreNames.contains(STORE_QUEUE)) {
        db.createObjectStore(STORE_QUEUE, { keyPath: "queue_id", autoIncrement: true });
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

function runTx(storeName, mode, handler) {
  return openHoldItDb().then(
    (db) =>
      new Promise((resolve, reject) => {
        const tx = db.transaction(storeName, mode);
        const store = tx.objectStore(storeName);
        const req = handler(store);
        req.onsuccess = () => resolve(req.result);
        req.onerror = () => reject(req.error);
      })
  );
}

export async function getAllLocalArticles() {
  const items = await runTx(STORE_ARTICLES, "readonly", (store) => store.getAll());
  return items.sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)));
}

export async function putLocalArticle(article) {
  const record = { ...article, local_key: article.local_key || article.client_id || `srv-${article.id}` };
  await runTx(STORE_ARTICLES, "readwrite", (store) => store.put(record));
  return record;
}

function highlightKey(hl) {
  return `${hl.quote || ""}\0${hl.note || ""}\0${hl.color || "coral"}`;
}

export async function replaceAllServerArticles(serverArticles) {
  const existing = await getAllLocalArticles();
  const queue = await getSyncQueue();
  const pendingDeleteIds = new Set(
    queue
      .filter((item) => item.op === "delete_article" && item.article_id != null)
      .map((item) => item.article_id)
  );
  const pendingLocal = existing.filter(
    (item) => item.sync_status === "pending" && !(item.id != null && pendingDeleteIds.has(item.id))
  );
  const pendingByClientId = new Map();
  const pendingById = new Map();
  pendingLocal.forEach((item) => {
    if (item.client_id) pendingByClientId.set(item.client_id, item);
    if (item.id != null) pendingById.set(item.id, item);
  });
  const consumed = new Set();

  const db = await openHoldItDb();
  await new Promise((resolve, reject) => {
    const tx = db.transaction(STORE_ARTICLES, "readwrite");
    const store = tx.objectStore(STORE_ARTICLES);
    store.clear();
    serverArticles.forEach((item) => {
      if (item.id != null && pendingDeleteIds.has(item.id)) {
        return;
      }
      const pending =
        (item.client_id && pendingByClientId.get(item.client_id)) ||
        (item.id != null && pendingById.get(item.id)) ||
        null;

      let mergedHighlights = item.highlights || [];
      let syncStatus = "synced";
      if (pending) {
        consumed.add(pending);
        const serverKeys = new Set(mergedHighlights.map(highlightKey));
        const unsyncedHighlights = (pending.highlights || []).filter(
          (hl) => !serverKeys.has(highlightKey(hl))
        );
        if (unsyncedHighlights.length > 0) {
          mergedHighlights = [...mergedHighlights, ...unsyncedHighlights];
          syncStatus = "pending";
        }
      }

      store.put({
        ...item,
        highlights: mergedHighlights,
        highlights_count: mergedHighlights.length,
        local_key: item.client_id || `srv-${item.id}`,
        sync_status: syncStatus
      });
    });
    pendingLocal.forEach((pending) => {
      if (!consumed.has(pending)) store.put(pending);
    });
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}

export async function deleteLocalArticle(localKey) {
  await runTx(STORE_ARTICLES, "readwrite", (store) => store.delete(localKey));
}

export async function enqueueSyncOp(op) {
  await runTx(STORE_QUEUE, "readwrite", (store) =>
    store.add({ ...op, queued_at: new Date().toISOString() })
  );
}

export async function getSyncQueue() {
  return runTx(STORE_QUEUE, "readonly", (store) => store.getAll());
}

export async function removeQueueItem(queueId) {
  await runTx(STORE_QUEUE, "readwrite", (store) => store.delete(queueId));
}

/** Keep a task for a later retry after a transient failure (429, 5xx, network). */
export async function postponeQueueItem(queueId, attempts, delayMs) {
  const db = await openHoldItDb();
  await new Promise((resolve, reject) => {
    const tx = db.transaction(STORE_QUEUE, "readwrite");
    const store = tx.objectStore(STORE_QUEUE);
    const req = store.get(queueId);
    req.onsuccess = () => {
      const task = req.result;
      if (!task) return;
      store.put({
        ...task,
        attempts,
        status: "retry",
        next_retry_at: new Date(Date.now() + delayMs).toISOString(),
        last_error: `transient failure, attempt ${attempts}`
      });
    };
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}

/** Mark a task as blocked after the retry budget is exhausted; it stays visible to the user. */
export async function markQueueItemBlocked(queueId, attempts, error) {
  const db = await openHoldItDb();
  await new Promise((resolve, reject) => {
    const tx = db.transaction(STORE_QUEUE, "readwrite");
    const store = tx.objectStore(STORE_QUEUE);
    const req = store.get(queueId);
    req.onsuccess = () => {
      const task = req.result;
      if (!task) return;
      store.put({
        ...task,
        attempts,
        status: "blocked",
        next_retry_at: null,
        last_error: error?.message || "sync failed"
      });
    };
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}

/** Re-arm every blocked task, used by the manual "Повторить синхронизацию" button. */
export async function unblockQueue() {
  const db = await openHoldItDb();
  await new Promise((resolve, reject) => {
    const tx = db.transaction(STORE_QUEUE, "readwrite");
    const store = tx.objectStore(STORE_QUEUE);
    const req = store.getAll();
    req.onsuccess = () => {
      for (const task of req.result || []) {
        if (task.status === "blocked") {
          store.put({ ...task, status: "retry", attempts: 0, next_retry_at: null });
        }
      }
    };
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}

export async function removeQueueItemsForArticle({ clientId = null, articleId = null } = {}) {
  if (!clientId && articleId == null) return;
  const db = await openHoldItDb();
  await new Promise((resolve, reject) => {
    const tx = db.transaction(STORE_QUEUE, "readwrite");
    const store = tx.objectStore(STORE_QUEUE);
    const req = store.getAll();
    req.onsuccess = () => {
      for (const task of req.result || []) {
        const taskClientId = task.client_id || task.payload?.client_id || null;
        const matchesClient = Boolean(clientId && taskClientId === clientId);
        const matchesArticle = Boolean(articleId != null && task.article_id === articleId);
        if (
          (matchesClient && (task.op === "create_article" || task.op === "add_highlight")) ||
          (matchesArticle && task.op === "add_highlight")
        ) {
          store.delete(task.queue_id);
        }
      }
    };
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}
