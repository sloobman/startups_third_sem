const QUEUE_KEY = "holdit_clipper_queue";
const API_URL_KEY = "holdit_api_url";
const LOCK_KEY = "holdit_clipper_lock";
const DEFAULT_API_URL = "http://127.0.0.1:8000/api/articles";
const FLUSH_ALARM = "holdit-flush-queue";

async function resolveApiUrl() {
  const stored = await chrome.storage.local.get(API_URL_KEY);
  return stored[API_URL_KEY] || DEFAULT_API_URL;
}

async function ensureFlushAlarm(hasPending) {
  if (!chrome.alarms) return;
  if (hasPending) {
    const existing = await chrome.alarms.get(FLUSH_ALARM);
    if (!existing) {
      chrome.alarms.create(FLUSH_ALARM, { periodInMinutes: 1 });
    }
  } else {
    await chrome.alarms.clear(FLUSH_ALARM);
  }
}

async function retryQueuedClips() {
  // Single-flight: the popup and the service worker must not send the same clip twice.
  const { [LOCK_KEY]: locked } = await chrome.storage.local.get(LOCK_KEY);
  if (locked && Date.now() - Number(locked) < 15000) return;
  await chrome.storage.local.set({ [LOCK_KEY]: Date.now() });

  try {
    const stored = await chrome.storage.local.get(QUEUE_KEY);
    const queue = Array.isArray(stored[QUEUE_KEY]) ? stored[QUEUE_KEY] : [];
    if (!queue.length) {
      await ensureFlushAlarm(false);
      return;
    }

    const apiUrl = await resolveApiUrl();
    const remaining = [];
    for (const item of queue) {
      try {
        const res = await fetch(apiUrl, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(item)
        });
        if (res.ok) continue;
        // 429 и 5xx — временные: запись остаётся в очереди и повторяется по alarm (QA: потеря данных).
        const isTransient = res.status >= 500 || [408, 425, 429].includes(res.status);
        if (isTransient) {
          remaining.push({ ...item, attempts: Number(item.attempts || 0) + 1 });
        }
        // Остальные 4xx — ошибки валидации, они не должны блокировать очередь.
      } catch {
        remaining.push({ ...item, attempts: Number(item.attempts || 0) + 1 });
      }
    }
    await chrome.storage.local.set({ [QUEUE_KEY]: remaining });
    await ensureFlushAlarm(remaining.length > 0);
  } finally {
    await chrome.storage.local.remove(LOCK_KEY);
  }
}

chrome.runtime.onInstalled.addListener(() => {
  retryQueuedClips();
});

chrome.runtime.onStartup.addListener(retryQueuedClips);

if (chrome.alarms?.onAlarm) {
  chrome.alarms.onAlarm.addListener((alarm) => {
    if (alarm.name === FLUSH_ALARM) retryQueuedClips();
  });
}

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg?.type === "FLUSH_QUEUE") {
    const setUrl = msg.apiUrl
      ? chrome.storage.local.set({ [API_URL_KEY]: msg.apiUrl })
      : Promise.resolve();
    let ok = true;
    setUrl
      .then(() => retryQueuedClips())
      .catch(() => {
        ok = false;
      })
      .finally(() => {
        sendResponse({ ok });
      });
    return true;
  }
});
