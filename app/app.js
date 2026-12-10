import { buildMarkdownExport, cleanArticleInput } from "./cleaner.js";
import {
  deleteLocalArticle,
  enqueueSyncOp,
  getAllLocalArticles,
  getSyncQueue,
  putLocalArticle,
  removeQueueItem,
  removeQueueItemsForArticle,
  replaceAllServerArticles
} from "./db.js";

const DEMO_NOISY_HTML = `<!doctype html>
<html>
<head><title>Асинхронная синхронизация в локальных веб-приложениях</title></head>
<body>
  <nav class="top-nav">Главная | Подписка | Войти</nav>
  <div class="ad-banner">Рекламный блок: купите курс за 99 000 руб.!</div>
  <article>
    <h1>Локальное хранение и офлайн-очередь в браузере</h1>
    <p>Когда пользователь сохраняет статью в дороге или при слабой сети, клиент обязан сначала зафиксировать очищенный текст в IndexedDB.</p>
    <p>Фоновая очередь повторно отправляет отложенные записи на серверный API сразу после восстановления соединения, сохраняя идемпотентность по client_id.</p>
    <div class="cookie-popup">Мы используем cookie для показа рекламы.</div>
    <p>Полнотекстовый поиск выполняется локально по заголовкам, тегам и выделениям без задержки на сетевой запрос.</p>
  </article>
  <script>console.log("tracking script removed");</script>
  <footer>© 2026 Пример портала</footer>
</body>
</html>`;

const state = {
  articles: [],
  selectedKey: null,
  query: "",
  typeFilter: "",
  offlineSimulated: false,
  readerFontPx: 16
};

const els = {
  syncBadge: document.getElementById("sync-status"),
  toggleOffline: document.getElementById("toggle-offline"),
  syncNow: document.getElementById("sync-now"),
  saveForm: document.getElementById("save-form"),
  inputUrl: document.getElementById("input-url"),
  inputTitle: document.getElementById("input-title"),
  inputType: document.getElementById("input-type"),
  inputTags: document.getElementById("input-tags"),
  inputHtml: document.getElementById("input-html"),
  fillSample: document.getElementById("fill-noisy-sample"),
  formFeedback: document.getElementById("form-feedback"),
  searchInput: document.getElementById("search-input"),
  searchMetrics: document.getElementById("search-metrics"),
  filterTabs: document.querySelectorAll("[data-type-filter]"),
  articleList: document.getElementById("article-list"),
  readerEmpty: document.getElementById("reader-empty"),
  readerArticle: document.getElementById("reader-article"),
  seedDemo: document.getElementById("seed-demo"),
  readerType: document.getElementById("reader-type"),
  readerReadingTime: document.getElementById("reader-reading-time"),
  readerSyncPill: document.getElementById("reader-sync-pill"),
  readerTitle: document.getElementById("reader-title"),
  readerLink: document.getElementById("reader-link"),
  readerTags: document.getElementById("reader-tags"),
  readerBody: document.getElementById("reader-body"),
  fontSmaller: document.getElementById("font-smaller"),
  fontLarger: document.getElementById("font-larger"),
  exportMd: document.getElementById("export-md"),
  deleteArticle: document.getElementById("delete-article"),
  highlightForm: document.getElementById("highlight-form"),
  highlightQuote: document.getElementById("highlight-quote"),
  highlightNote: document.getElementById("highlight-note"),
  highlightFeedback: document.getElementById("highlight-feedback"),
  highlightsList: document.getElementById("highlights-list")
};

let lastRenderedKey = null;

function isNetworkAllowed() {
  return navigator.onLine && !state.offlineSimulated;
}

function setFeedback(text, isError = false) {
  els.formFeedback.textContent = text;
  els.formFeedback.classList.toggle("is-error", isError);
}

function setHighlightFeedback(text, isError = false) {
  if (!els.highlightFeedback) return;
  els.highlightFeedback.textContent = text;
  els.highlightFeedback.classList.toggle("is-error", isError);
}

function isValidHttpUrl(rawUrl) {
  const cleaned = String(rawUrl || "").trim();
  if (!cleaned || /\s/.test(cleaned)) return false;
  try {
    const parsed = new URL(cleaned);
    return (parsed.protocol === "http:" || parsed.protocol === "https:") && Boolean(parsed.host);
  } catch {
    return false;
  }
}

function updateNetworkBadge(queueCount = 0) {
  const online = isNetworkAllowed();
  els.syncBadge.classList.toggle("is-offline", !online);
  els.syncBadge.textContent = online
    ? queueCount > 0 ? `Онлайн (в очереди: ${queueCount})` : "Онлайн"
    : queueCount > 0 ? `Офлайн (в очереди: ${queueCount})` : "Офлайн (IndexedDB)";
}

function parseTags(raw) {
  return Array.from(new Set(String(raw || "").split(",").map((t) => t.trim()).filter(Boolean)));
}

function makeClientId(prefix = "cli") {
  return `${prefix}-${Date.now()}-${Math.random().toString(16).slice(2, 8)}`;
}

async function fetchJson(url, options = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...options
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(data.detail || `HTTP ${res.status}`);
    err.status = res.status;
    throw err;
  }
  return data;
}

function filterArticles() {
  const t0 = performance.now();
  const q = state.query.trim().toLowerCase();
  const filtered = state.articles.filter((item) => {
    if (state.typeFilter && item.content_type !== state.typeFilter) return false;
    if (!q) return true;
    const haystack = [
      item.title,
      item.url,
      item.cleaned_text,
      ...(item.tags || []),
      ...(item.highlights || []).map((h) => `${h.quote} ${h.note}`)
    ]
      .join(" ")
      .toLowerCase();
    return haystack.includes(q);
  });
  const elapsedMs = (performance.now() - t0).toFixed(2);
  return { filtered, elapsedMs };
}

function renderList() {
  const { filtered, elapsedMs } = filterArticles();
  els.searchMetrics.textContent = `${filtered.length} из ${state.articles.length} • ${elapsedMs} мс`;

  if (!filtered.length) {
    const empty = document.createElement("p");
    empty.textContent = state.articles.length ? "По вашему запросу ничего не найдено." : "Библиотека пока пуста.";
    els.articleList.replaceChildren(empty);
    return;
  }

  const cards = filtered.map((item) => {
    const card = document.createElement("button");
    card.type = "button";
    card.role = "listitem";
    card.className = "article-card";
    if (item.local_key === state.selectedKey) card.classList.add("is-selected");

    const top = document.createElement("div");
    top.className = "article-card-top";
    const typeSpan = document.createElement("span");
    typeSpan.textContent = `${item.content_type} • ${item.reading_minutes} мин`;
    const statusSpan = document.createElement("span");
    statusSpan.textContent = item.sync_status === "pending" ? "ожидает сети" : "в облаке";
    top.append(typeSpan, statusSpan);

    const titleEl = document.createElement("strong");
    titleEl.textContent = item.title;

    const summaryEl = document.createElement("p");
    summaryEl.textContent = (item.cleaned_text || "").slice(0, 110);

    card.append(top, titleEl, summaryEl);
    card.addEventListener("click", () => {
      state.selectedKey = item.local_key;
      renderList();
      renderReader();
    });
    return card;
  });

  els.articleList.replaceChildren(...cards);
}

function renderReader() {
  const article = state.articles.find((item) => item.local_key === state.selectedKey);
  if (!article) {
    lastRenderedKey = null;
    setHighlightFeedback("");
    els.readerEmpty.hidden = false;
    els.readerArticle.hidden = true;
    return;
  }
  if (article.local_key !== lastRenderedKey) {
    lastRenderedKey = article.local_key;
    setHighlightFeedback("");
  }

  els.readerEmpty.hidden = true;
  els.readerArticle.hidden = false;
  els.readerType.textContent = article.content_type;
  els.readerReadingTime.textContent = `${article.reading_minutes} мин • ${article.word_count} сл.`;
  els.readerSyncPill.textContent = article.sync_status === "pending" ? "локально (ожидает синк)" : "синхронизировано";
  els.readerSyncPill.classList.toggle("is-pending", article.sync_status === "pending");

  els.readerTitle.textContent = article.title;
  els.readerLink.textContent = article.url;
  els.readerLink.href = article.url;

  const tagChips = (article.tags || []).map((tag) => {
    const chip = document.createElement("span");
    chip.className = "tag-chip";
    chip.textContent = `#${tag}`;
    return chip;
  });
  els.readerTags.replaceChildren(...tagChips);

  const paragraphs = (article.cleaned_text || "").split(/\n{2,}/).filter(Boolean);
  const paraEls = paragraphs.map((text) => {
    const p = document.createElement("p");
    p.className = "reader-paragraph";
    p.textContent = text;
    p.title = "Нажмите, чтобы скопировать фрагмент в форму выделения";
    p.addEventListener("click", () => {
      els.highlightQuote.value = text.slice(0, 180);
      els.highlightQuote.focus();
    });
    return p;
  });
  els.readerBody.style.setProperty("--reader-font-size", `${state.readerFontPx}px`);
  els.readerBody.replaceChildren(...paraEls);

  const hlEls = (article.highlights || []).map((hl) => {
    const li = document.createElement("li");
    li.className = "highlight-item";
    const quote = document.createElement("blockquote");
    quote.textContent = hl.quote;
    li.append(quote);
    if (hl.note) {
      const note = document.createElement("p");
      note.textContent = hl.note;
      li.append(note);
    }
    return li;
  });
  els.highlightsList.replaceChildren(...hlEls);
}

async function flushSyncQueue() {
  if (!isNetworkAllowed()) return;
  const queue = await getSyncQueue();
  const createdIdByClientId = new Map();
  for (const task of queue) {
    try {
      if (task.op === "create_article") {
        const created = await fetchJson("/api/articles", {
          method: "POST",
          body: JSON.stringify(task.payload)
        });
        const createdClientId = created.client_id || task.payload?.client_id;
        if (createdClientId) {
          createdIdByClientId.set(createdClientId, created.id);
        }
        await putLocalArticle({ ...created, local_key: createdClientId || `srv-${created.id}`, sync_status: "synced" });
        await removeQueueItem(task.queue_id);
      } else if (task.op === "add_highlight") {
        let serverId = task.article_id || (task.client_id ? createdIdByClientId.get(task.client_id) : null);
        if (!serverId && task.client_id) {
          const all = await fetchJson("/api/articles");
          const match = (all.items || []).find((a) => a.client_id === task.client_id);
          serverId = match?.id;
        }
        if (serverId) {
          await fetchJson(`/api/articles/${serverId}/highlights`, {
            method: "POST",
            body: JSON.stringify(task.payload)
          });
          await removeQueueItem(task.queue_id);
        } else {
          const remainingQueue = await getSyncQueue();
          const hasPendingCreate = Boolean(
            task.client_id &&
              remainingQueue.some(
                (q) => q.op === "create_article" && (q.client_id === task.client_id || q.payload?.client_id === task.client_id)
              )
          );
          if (!hasPendingCreate) {
            await removeQueueItem(task.queue_id);
          }
        }
      } else if (task.op === "delete_article") {
        if (task.article_id) {
          await fetchJson(`/api/articles/${task.article_id}`, { method: "DELETE" }).catch((err) => {
            if (err.status && err.status >= 400 && err.status < 500) return null;
            throw err;
          });
        }
        await removeQueueItem(task.queue_id);
      }
    } catch (err) {
      if (err.status && err.status >= 400 && err.status < 500) {
        await removeQueueItem(task.queue_id);
        continue;
      }
      break;
    }
  }
}

async function refreshLibrary() {
  if (isNetworkAllowed()) {
    try {
      await flushSyncQueue();
      const data = await fetchJson("/api/articles");
      await replaceAllServerArticles(data.items || []);
    } catch {
      // Fallback to IndexedDB when backend is unreachable
    }
  }
  state.articles = await getAllLocalArticles();
  if (state.selectedKey && !state.articles.some((a) => a.local_key === state.selectedKey)) {
    state.selectedKey = state.articles[0]?.local_key || null;
  } else if (!state.selectedKey && state.articles.length) {
    state.selectedKey = state.articles[0].local_key;
  }
  const q = await getSyncQueue();
  updateNetworkBadge(q.length);
  renderList();
  renderReader();
}

async function saveArticleRecord({ url, title, content_type, tags, raw_html }) {
  const cleaned = cleanArticleInput(raw_html, title);
  if (!cleaned.cleanedText) {
    throw new Error("После очистки не осталось текста для сохранения.");
  }
  const finalTitle = cleaned.title || "Без заголовка";
  const clientId = makeClientId();
  const payload = {
    client_id: clientId,
    url,
    title: finalTitle,
    content_type,
    tags,
    raw_html
  };

  if (isNetworkAllowed()) {
    try {
      const serverDoc = await fetchJson("/api/articles", {
        method: "POST",
        body: JSON.stringify(payload)
      });
      const local = await putLocalArticle({
        ...serverDoc,
        local_key: serverDoc.client_id || `srv-${serverDoc.id}`,
        sync_status: "synced"
      });
      state.selectedKey = local.local_key;
      await refreshLibrary();
      setFeedback("Статья очищена, сохранена в IndexedDB и синхронизирована с API.");
      return;
    } catch (err) {
      if (err.status && err.status >= 400 && err.status < 500) {
        throw err;
      }
      // Fall through to offline queue on network or 5xx failure
    }
  }

  const localOffline = await putLocalArticle({
    local_key: clientId,
    client_id: clientId,
    id: null,
    url,
    title: finalTitle,
    content_type,
    tags,
    cleaned_text: cleaned.cleanedText,
    word_count: cleaned.wordCount,
    reading_minutes: cleaned.readingMinutes,
    highlights: [],
    created_at: new Date().toISOString(),
    sync_status: "pending"
  });
  await enqueueSyncOp({ op: "create_article", payload });
  state.selectedKey = localOffline.local_key;
  await refreshLibrary();
  setFeedback("Нет сети: материал сохранён в IndexedDB и поставлен в очередь синхронизации.");
}

els.fillSample.addEventListener("click", () => {
  els.inputUrl.value = "https://habr.com/ru/articles/holdit-offline-sync/";
  els.inputTitle.value = "";
  els.inputType.value = "article";
  els.inputTags.value = "offline, indexeddb, architecture";
  els.inputHtml.value = DEMO_NOISY_HTML;
  setFeedback("Вставлен пример HTML с рекламой, скриптом и навигацией.");
});

els.saveForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const url = els.inputUrl.value.trim();
  const rawHtml = els.inputHtml.value.trim();
  if (!isValidHttpUrl(url)) {
    setFeedback("Укажите корректный URL (http:// или https:// без пробелов).", true);
    return;
  }
  if (!rawHtml) {
    setFeedback("Добавьте HTML-разметку или текст статьи.", true);
    return;
  }

  try {
    await saveArticleRecord({
      url,
      title: els.inputTitle.value,
      content_type: els.inputType.value,
      tags: parseTags(els.inputTags.value),
      raw_html: rawHtml
    });
    els.saveForm.reset();
  } catch (err) {
    setFeedback(err.message, true);
  }
});

els.searchInput.addEventListener("input", () => {
  state.query = els.searchInput.value;
  renderList();
});

els.filterTabs.forEach((tab) => {
  tab.addEventListener("click", () => {
    els.filterTabs.forEach((t) => {
      t.classList.remove("is-active");
      t.setAttribute("aria-selected", "false");
    });
    tab.classList.add("is-active");
    tab.setAttribute("aria-selected", "true");
    state.typeFilter = tab.dataset.typeFilter || "";
    renderList();
  });
});

els.toggleOffline.addEventListener("click", async () => {
  state.offlineSimulated = !state.offlineSimulated;
  els.toggleOffline.setAttribute("aria-pressed", String(state.offlineSimulated));
  els.toggleOffline.textContent = state.offlineSimulated
    ? "Симуляция офлайна: вкл"
    : "Симуляция офлайна: выкл";
  await refreshLibrary();
});

els.syncNow.addEventListener("click", refreshLibrary);
window.addEventListener("online", refreshLibrary);
window.addEventListener("offline", refreshLibrary);

els.fontSmaller.addEventListener("click", () => {
  state.readerFontPx = Math.max(13, state.readerFontPx - 1);
  renderReader();
});

els.fontLarger.addEventListener("click", () => {
  state.readerFontPx = Math.min(22, state.readerFontPx + 1);
  renderReader();
});

els.exportMd.addEventListener("click", () => {
  const article = state.articles.find((a) => a.local_key === state.selectedKey);
  if (!article) return;
  const blob = new Blob([buildMarkdownExport(article)], { type: "text/markdown;charset=utf-8" });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = `holdit-${article.id || "local"}.md`;
  link.click();
  URL.revokeObjectURL(link.href);
});

els.deleteArticle.addEventListener("click", async () => {
  const article = state.articles.find((a) => a.local_key === state.selectedKey);
  if (!article) return;
  await deleteLocalArticle(article.local_key);
  await removeQueueItemsForArticle({ clientId: article.client_id, articleId: article.id });
  if (isNetworkAllowed() && article.id) {
    try {
      await fetchJson(`/api/articles/${article.id}`, { method: "DELETE" });
    } catch (err) {
      if (!(err.status && err.status >= 400 && err.status < 500)) {
        await enqueueSyncOp({ op: "delete_article", article_id: article.id, client_id: article.client_id });
      }
    }
  } else if (article.id) {
    await enqueueSyncOp({ op: "delete_article", article_id: article.id, client_id: article.client_id });
  }
  state.selectedKey = null;
  await refreshLibrary();
});

els.highlightForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const article = state.articles.find((a) => a.local_key === state.selectedKey);
  const quote = els.highlightQuote.value.trim();
  const note = els.highlightNote.value.trim();
  if (!article || !quote) return;

  setHighlightFeedback("");
  const highlightClientId = makeClientId("hl");
  const payload = { quote, note, color: "coral", client_id: highlightClientId };
  if (isNetworkAllowed() && article.id) {
    try {
      await fetchJson(`/api/articles/${article.id}/highlights`, {
        method: "POST",
        body: JSON.stringify(payload)
      });
      els.highlightForm.reset();
      await refreshLibrary();
      setHighlightFeedback("Выделение сохранено и синхронизировано.");
      return;
    } catch (err) {
      if (err.status && err.status >= 400 && err.status < 500) {
        setHighlightFeedback(`Ошибка сохранения выделения (${err.status}): ${err.message}`, true);
        return;
      }
      // Fallback to local queue on network or 5xx failure
    }
  }

  article.highlights = [...(article.highlights || []), { ...payload, created_at: new Date().toISOString() }];
  article.sync_status = "pending";
  await putLocalArticle(article);
  await enqueueSyncOp({
    op: "add_highlight",
    article_id: article.id,
    client_id: article.client_id,
    payload
  });
  els.highlightForm.reset();
  await refreshLibrary();
  setHighlightFeedback("Нет сети: выделение сохранено локально в очереди.");
});

els.seedDemo.addEventListener("click", async () => {
  try {
    await saveArticleRecord({
      url: "https://developer.mozilla.org/en-US/docs/Web/API/IndexedDB_API",
      title: "Как IndexedDB обеспечивает мгновенный офлайн-доступ",
      content_type: "article",
      tags: ["indexeddb", "offline"],
      raw_html: DEMO_NOISY_HTML
    });
    await saveArticleRecord({
      url: "https://example.org/reports/read-it-later-2026.pdf",
      title: "Сравнительный разбор форматов отложенного чтения",
      content_type: "pdf",
      tags: ["research", "pdf"],
      raw_html: "Отложенное чтение востребовано среди студентов и продуктовых аналитиков.\n\nЛокальный полнотекстовый поиск экономит время при подготовке отчётов."
    });
  } catch (err) {
    setFeedback(err?.message || "Не удалось загрузить тестовый архив.", true);
  }
});

refreshLibrary();
