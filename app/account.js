// A document keeps a single immutable identity for its entire lifetime.
// Tokens from old builds do not carry a trusted profile, so require a new login.
export const SERVER = (localStorage.getItem("holdit_server") || location.origin).replace(/\/+$/, "");
export const SESSION_KEY = "holdit_session_v2";
const stored = JSON.parse(localStorage.getItem(SESSION_KEY) || "null");
export const current = stored?.server === SERVER && stored?.token && stored?.user?.id ? stored : null;
export const namespace = JSON.stringify([SERVER, current?.user.id ?? "guest", current?.user.email ?? ""]);

function resetPage() {
  document.body.hidden = true;
  location.reload();
}

export function changeSession(session) {
  localStorage.removeItem("holdit_token");
  if (session) {
    localStorage.setItem(SESSION_KEY, JSON.stringify({ ...session, server: SERVER }));
  } else {
    localStorage.removeItem(SESSION_KEY);
  }
  resetPage();
}

window.addEventListener("storage", event => {
  if ([SESSION_KEY, "holdit_server", null].includes(event.key)) resetPage();
});
window.addEventListener("pageshow", event => {
  if (event.persisted) resetPage();
});
