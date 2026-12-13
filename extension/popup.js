(function initHoldItPopup() {
  const byId = id => document.getElementById(id);
  let owner = "";
  const form = document.getElementById("clipper-form");
  const titleEl = document.getElementById("clip-title");
  const urlEl = document.getElementById("clip-url");
  const tagsEl = document.getElementById("clip-tags");
  const contentEl = document.getElementById("clip-content");
  const statusEl = document.getElementById("popup-status");
  const queuePill = document.getElementById("queue-count");
  const flushBtn = document.getElementById("flush-btn");
  function setStatus(text, mode = "ok") {
    statusEl.classList.remove("is-queued", "is-error");
    if (mode === "queued") statusEl.classList.add("is-queued");
    if (mode === "error") statusEl.classList.add("is-error");
    statusEl.textContent = text;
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


  async function send(type, fields = {}) {
    const buttons = document.querySelectorAll("button");
    buttons.forEach(b => b.disabled = true);
    try {
      const result = await chrome.runtime.sendMessage({ type, owner, ...fields });
      if ("owner" in result) {
        if (owner && result.owner !== owner) form.reset();
        owner = result.owner;
        byId("sign-in").hidden = !!owner;
        byId("account").hidden = form.hidden = !owner;
        byId("who").textContent = result.email;
        queuePill.textContent = "Очередь: " + result.pending;
      }
      if (result.error) return setStatus(result.error, "error");
      if (result.expired) return setStatus("Сеанс истёк. Войдите снова для отправки очереди.", "queued");
      if (!owner) return setStatus("Войдите под своей учётной записью библиотеки.");
      if (type === "LOGIN" || type === "STATUS") await inspectActiveTab();
      if (result.saved) return setStatus("Сохранено на сервер (ID #" + result.saved + ").");
      if (result.pending) return setStatus(result.status ?
        "Ответ сервера " + result.status + ". Запись в очереди." :
        "Запись в очереди. Повторим после подключения.", "queued");
      setStatus(type === "FLUSH" ? "Очередь пуста." : "Готов к сохранению текущей вкладки.");
    } catch {
      setStatus("Откройте клиппер заново.", "error");
    } finally {
      buttons.forEach(b => b.disabled = false);
    }
  }

  byId("sign-in").addEventListener("submit", event => {
    event.preventDefault();
    const password = byId("password").value;
    byId("password").value = "";
    send("LOGIN", { email: byId("email").value.trim(), password });
    byId("email").value = "";
  });
  byId("logout").addEventListener("click", () => send("LOGOUT"));
  flushBtn.addEventListener("click", () => send("FLUSH"));
  form.addEventListener("submit", event => {
    event.preventDefault();
    send("SAVE", { item: {
      client_id: "ext-" + crypto.randomUUID(),
      title: titleEl.value.trim(), url: urlEl.value.trim(),
      content_type: "article", content: contentEl.value.trim(),
      tags: tagsEl.value.split(",").map(tag => tag.trim()).filter(Boolean)
    }});
  });
  send("STATUS");
})();
