// The service worker is the only writer of extension state.
const API = "http://127.0.0.1:8000/api";
const ALARM = "holdit-v2-retry";
const SESSION = "holdit-v2-account";
const local = chrome.storage.local;
const ephemeral = chrome.storage.session;
const active = async () => (await ephemeral.get(SESSION))[SESSION];
const scope = s => JSON.stringify([API, s.user.id, s.user.email]);
const key = s => "holdit-v2-queue:" + scope(s);
const queue = async s => (await local.get(key(s)))[key(s)] || [];

async function schedule(pending) {
  if (!pending) return chrome.alarms.clear(ALARM);
  if (!await chrome.alarms.get(ALARM)) await chrome.alarms.create(ALARM, { periodInMinutes: 1 });
}

async function clearSession() {
  await ephemeral.remove(SESSION);
  await schedule(false);
}

async function view(s, extra = {}) {
  return { email: s?.user.email || "", owner: s ? scope(s) : "",
    pending: s ? (await queue(s)).length : 0, ...extra };
}

async function drain(s, wanted) {
  const items = await queue(s);
  let saved = null, status = 0;
  while (items.length) {
    const item = items[0];
    try {
      const response = await fetch(API + "/articles", {
        method: "POST", redirect: "error", signal: AbortSignal.timeout(8000),
        headers: { "Content-Type": "application/json", Authorization: "Bearer " + s.token },
        body: JSON.stringify(item)
      });
      status = response.status;
      if (status === 401) {
        await clearSession();
        return view(null, { expired: true });
      }
      if (status === 422) {
        // A bad clip must not prevent delivery of later valid items. The open
        // popup keeps the form. Preserve rejected offline drafts per owner.
        if (item.client_id !== wanted) {
          await local.set({ ["holdit-v2-draft:" + scope(s) + ":" + item.client_id]: item });
        }
        items.shift();
        await local.set({ [key(s)]: items });
        if (item.client_id === wanted) {
          await schedule(items.length > 0);
          return view(s, { status, error: "Ошибка 422. Проверьте адрес и текст статьи." });
        }
        continue;
      }
      if (!response.ok) break;
      const body = await response.json();
      if (body.client_id !== item.client_id || !body.id) break;
      if (!wanted || item.client_id === wanted) saved = body.id;
      items.shift();
      await local.set({ [key(s)]: items });
    } catch {
      status = 0;
      break;
    }
  }
  await schedule(items.length > 0 && (!status || status >= 500 || [408, 425, 429].includes(status)));
  return view(s, { saved, status });
}

async function handle(msg) {
  const s = await active();
  if (msg.type === "STATUS") return view(s);
  if (msg.type === "LOGIN") {
    const res = await fetch(API + "/auth/login", {
      method: "POST", redirect: "error", signal: AbortSignal.timeout(8000),
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email: msg.email, password: msg.password })
    });
    if (!res.ok) return view(s, { error: "Не удалось войти. Проверьте почту и пароль." });
    const data = await res.json();
    await ephemeral.set({ [SESSION]: data });
    return drain(data);
  }
  if (!s || (msg.type !== "TIMER" && scope(s) !== msg.owner))
    return view(s, { error: "Сеанс изменился. Откройте клиппер заново." });
  if (msg.type === "LOGOUT") {
    await clearSession();
    return view(null);
  }
  if (msg.type === "SAVE") {
    const items = await queue(s);
    items.push(msg.item);
    await local.set({ [key(s)]: items });
    await schedule(true);
    return drain(s, msg.item.client_id);
  }
  if (msg.type === "FLUSH" || msg.type === "TIMER") return drain(s);
  return view(s);
}

let tail = Promise.resolve();
function enqueue(msg) {
  tail = tail.then(() => handle(msg)).catch(() => ({ error: "Проверьте подключение к серверу." }));
  return tail;
}
chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  if (sender.url !== chrome.runtime.getURL("popup.html")) return false;
  enqueue(msg).then(reply);
  return true;
});
chrome.alarms.onAlarm.addListener(alarm => {
  if (alarm.name === ALARM) enqueue({ type: "TIMER" });
});
