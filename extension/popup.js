(function initHoldItPopup() {
  const QUEUE_KEY = "holdit_clipper_queue";
  const API_URL_KEY = "holdit_api_url";
  const isHttp = window.location.protocol.startsWith("http");
  const API_BASE = isHttp
    ? `${window.location.origin}/api/articles`
    : "http://127.0.0.1:8000/api/articles";
  const LIBRARY_URL = isHttp
    ? "../app/index.html"
    : "http://127.0.0.1:8000/app/index.html";

  const form = document.getElementById("clipper-form");
  const titleEl = document.getElementById("clip-title");
  const urlEl = document.getElementById("clip-url");
  const tagsEl = document.getElementById("clip-tags");
  const contentEl = document.getElementById("clip-content");
  const statusEl = document.getElementById("popup-status");
  const queuePill = document.getElementById("queue-count");
  const flushBtn = document.getElementById("flush-btn");
  const libraryLink = document.querySelector(".popup-link");

  const hasChromeStorage = typeof chrome !== "undefined" && Boolean(chrome.storage?.local);

  if (libraryLink) {
    libraryLink.href = LIBRARY_URL;
    if (!isHttp) {
      libraryLink.target = "_blank";
      libraryLink.rel = "noopener noreferrer";
      if (typeof chrome !== "undefined" && chrome.tabs?.create) {
        libraryLink.addEventListener("click", (event) => {
          event.preventDefault();
          chrome.tabs.create({ url: LIBRARY_URL });
        });
      }
    }
  }

  function setStatus(text, mode = "ok") {
    statusEl.classList.remove("is-queued", "is-error");
    if (mode === "queued") statusEl.classList.add("is-queued");
    if (mode === "error") statusEl.classList.add("is-error");
    statusEl.textContent = text;
  }

  function triggerBackgroundFlush() {
    if (typeof chrome !== "undefined" && chrome.runtime?.sendMessage) {
      try {
        chrome.runtime.sendMessage({ type: "FLUSH_QUEUE", apiUrl: API_BASE }, () => {
          void chrome.runtime?.lastError;
        });
      } catch {
        // Ignore when running outside an extension service worker
      }
    }
  }

  async function readQueue() {
    if (hasChromeStorage) {
      const data = await chrome.storage.local.get(QUEUE_KEY);
      return Array.isArray(data[QUEUE_KEY]) ? data[QUEUE_KEY] : [];
    }
    try {
      return JSON.parse(localStorage.getItem(QUEUE_KEY) || "[]");
    } catch {
      return [];
    }
  }

  async function writeQueue(items) {
    if (hasChromeStorage) {
      await chrome.storage.local.set({ [QUEUE_KEY]: items, [API_URL_KEY]: API_BASE });
    } else {
      localStorage.setItem(QUEUE_KEY, JSON.stringify(items));
    }
    queuePill.textContent = `Очередь: ${items.length}`;
  }

  const RETRYABLE = new Set([408, 425, 429]);

  function isTransient(err) {
    if (!err.status) return true;
    if (err.status >= 500) return true;
    return RETRYABLE.has(err.status);
  }

  async function sendPayload(payload) {
    const res = await fetch(API_BASE, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    if (!res.ok) {
      const errBody = await res.json().catch(() => ({}));
      const err = new Error(errBody.detail || `HTTP ${res.status}`);
      err.status = res.status;
      err.retryAfter = res.headers.get("Retry-After");
      throw err;
    }
    return res.json();
  }

  async function flushQueue() {
    const queue = await readQueue();
    if (!queue.length) {
      setStatus("Очередь пуста.");
      return;
    }
    const remaining = [];
    let syncedCount = 0;
    let droppedCount = 0;
    let retryCount = 0;
    for (const item of queue) {
      try {
        await sendPayload(item);
        syncedCount += 1;
      } catch (err) {
        if (isTransient(err)) {
          // 429/5xx/network must never drop the clip: keep it for the background retry.
          remaining.push({ ...item, attempts: Number(item.attempts || 0) + 1 });
          retryCount += 1;
        } else {
          droppedCount += 1;
        }
      }
    }
    await writeQueue(remaining);
    if (remaining.length) {
      triggerBackgroundFlush();
      setStatus(
        `Отправлено: ${syncedCount}, ждут повтора: ${retryCount}, отклонено (4xx): ${droppedCount}.`,
        "queued"
      );
    } else if (droppedCount > 0) {
      setStatus(`Синхронизировано: ${syncedCount}, отклонено (4xx): ${droppedCount}.`, "error");
    } else {
      setStatus(`Синхронизировано записей из очереди: ${syncedCount}.`);
    }
  }

  async function inspectActiveTab() {
    if (typeof chrome === "undefined" || !chrome.tabs?.query || !chrome.scripting?.executeScript) {
      return;
    }
    try {
      const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
      if (!tab?.id) return;
      const [{ result }] = await chrome.scripting.executeScript({
        target: { tabId: tab.id },
        files: ["content.js"]
      });
      if (result) {
        if (result.title) titleEl.value = result.title;
        if (result.url) urlEl.value = result.url;
        if (result.content) contentEl.value = result.content;
      }
    } catch {
      // Keep default form values on restricted tabs
    }
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const payload = {
      client_id: `ext-${Date.now()}-${Math.random().toString(16).slice(2, 7)}`,
      title: titleEl.value.trim(),
      url: urlEl.value.trim(),
      content_type: "article",
      tags: tagsEl.value.split(",").map((t) => t.trim()).filter(Boolean),
      content: contentEl.value.trim()
    };

    try {
      const saved = await sendPayload(payload);
      setStatus(`Сохранено на сервер (ID #${saved.id}).`);
    } catch (err) {
      if (!isTransient(err)) {
        setStatus(`Ошибка валидации (${err.status}): ${err.message}`, "error");
        return;
      }
      const queue = await readQueue();
      queue.push(payload);
      await writeQueue(queue);
      triggerBackgroundFlush();
      setStatus("Сервер недоступен: запись добавлена в локальную очередь.", "queued");
    }
  });

  flushBtn.addEventListener("click", flushQueue);

  readQueue().then((items) => {
    queuePill.textContent = `Очередь: ${items.length}`;
    if (items.length && navigator.onLine) {
      triggerBackgroundFlush();
    }
  });
  inspectActiveTab();
})();
