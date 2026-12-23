import { escapeHtml, renderMarkdown } from "./markdown.js";

const $ = (sel) => document.querySelector(sel);
const csrf = document.querySelector('meta[name="csrf-token"]').content;

const el = {
  history: $("#history"), search: $("#history-search"), newChat: $("#new-chat"),
  messages: $("#messages"), empty: $("#empty-state"), title: $("#chat-title"),
  actions: $("#chat-actions"), rename: $("#rename-chat"), del: $("#delete-chat"),
  form: $("#composer"), prompt: $("#prompt"), send: $("#send"), stop: $("#stop"),
  charCount: $("#char-count"), sidebar: $("#sidebar"), scrim: $("#scrim"),
  openSidebar: $("#open-sidebar"), toasts: $("#toasts"),
  modal: $("#modal"), modalTitle: $("#modal-title"), modalText: $("#modal-text"),
  modalInput: $("#modal-input"), modalConfirm: $("#modal-confirm"),
};

const state = {
  conversationId: document.body.dataset.conversationId || null,
  conversations: [],
  streaming: false,
  controller: null,
};

// ── API helper ───────────────────────────────────────────────────────────
async function api(path, { method = "GET", body, signal } = {}) {
  const res = await fetch(path, {
    method, signal, credentials: "same-origin",
    headers: { "Content-Type": "application/json", "X-CSRFToken": csrf, Accept: "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (res.status === 401) { window.location = "/login?next=" + encodeURIComponent(location.pathname); throw new Error("auth"); }
  if (!res.ok && !(res.headers.get("content-type") || "").includes("event-stream")) {
    let msg = `Request failed (${res.status})`;
    try { msg = (await res.json()).message || msg; } catch {}
    throw new Error(msg);
  }
  return res;
}

function toast(message, kind = "info") {
  const t = document.createElement("div");
  t.className = `toast toast-${kind}`;
  t.textContent = message;
  el.toasts.appendChild(t);
  setTimeout(() => t.classList.add("toast-out"), 3800);
  setTimeout(() => t.remove(), 4400);
}

function modal({ title, text = "", input = null, confirmLabel = "Confirm", danger = false }) {
  return new Promise((resolve) => {
    el.modalTitle.textContent = title;
    el.modalText.textContent = text;
    el.modalInput.hidden = input === null;
    el.modalInput.value = input ?? "";
    el.modalConfirm.textContent = confirmLabel;
    el.modalConfirm.className = danger ? "btn btn-danger" : "btn btn-primary";
    el.modal.returnValue = "";
    el.modal.showModal();
    if (input !== null) setTimeout(() => { el.modalInput.focus(); el.modalInput.select(); }, 30);
    el.modal.addEventListener("close", function onClose() {
      el.modal.removeEventListener("close", onClose);
      resolve(el.modal.returnValue === "ok" ? (input !== null ? el.modalInput.value.trim() : true) : null);
    });
  });
}

// ── History sidebar ──────────────────────────────────────────────────────
function bucket(iso) {
  const d = new Date(iso), now = new Date();
  const startOfDay = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const days = Math.round((startOfDay(now) - startOfDay(d)) / 86400000);
  if (days <= 0) return "Today";
  if (days === 1) return "Yesterday";
  if (days < 7) return "Previous 7 days";
  if (days < 30) return "Previous 30 days";
  return d.toLocaleDateString(undefined, { month: "long", year: "numeric" });
}

function renderHistory() {
  const list = state.conversations;
  if (!list.length) {
    el.history.innerHTML = `<p class="history-empty">${el.search.value ? "No conversations match your search." : "Your conversations will appear here."}</p>`;
    return;
  }
  const groups = new Map();
  for (const c of list) {
    const k = bucket(c.updated_at);
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k).push(c);
  }
  el.history.innerHTML = [...groups].map(([label, items]) => `
    <div class="history-group">
      <h4>${escapeHtml(label)}</h4>
      ${items.map((c) => `
        <a class="history-item${c.id === state.conversationId ? " active" : ""}" href="/chat/${encodeURIComponent(c.id)}" data-id="${escapeHtml(c.id)}">
          <span class="history-title">${escapeHtml(c.title)}</span>
          <span class="history-count">${c.message_count ?? ""}</span>
        </a>`).join("")}
    </div>`).join("");
}

async function loadHistory(q = "") {
  try {
    const res = await api(`/api/conversations${q ? "?q=" + encodeURIComponent(q) : ""}`);
    state.conversations = (await res.json()).conversations;
    renderHistory();
  } catch (e) { if (e.message !== "auth") toast(e.message, "error"); }
}

let searchTimer;
el.search.addEventListener("input", () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => loadHistory(el.search.value.trim()), 250);
});

el.history.addEventListener("click", (e) => {
  const a = e.target.closest(".history-item");
  if (!a) return;
  e.preventDefault();
  if (state.streaming) return toast("Please wait for the current answer to finish.");
  openConversation(a.dataset.id, true);
  closeSidebar();
});

// ── Messages ─────────────────────────────────────────────────────────────
function setHeader(title) {
  el.title.textContent = title || "New conversation";
  el.actions.hidden = !state.conversationId;
  document.title = `${title || "Chat"} · MediQuery`;
}

function resetChat() {
  state.conversationId = null;
  el.messages.querySelectorAll(".msg").forEach((n) => n.remove());
  el.empty.hidden = false;
  setHeader();
  history.pushState({}, "", "/chat");
  renderHistory();
  el.prompt.focus();
}

function scrollToBottom(force = false) {
  const m = el.messages;
  if (force || m.scrollHeight - m.scrollTop - m.clientHeight < 160) m.scrollTop = m.scrollHeight;
}

function userBubble(text) {
  const div = document.createElement("div");
  div.className = "msg msg-user";
  div.innerHTML = `<div class="bubble">${escapeHtml(text).replace(/\n/g, "<br>")}</div>`;
  el.messages.appendChild(div);
  return div;
}

function assistantBubble() {
  const div = document.createElement("div");
  div.className = "msg msg-bot";
  div.innerHTML = `
    <span class="bot-avatar" aria-hidden="true"><svg viewBox="0 0 32 32"><path d="M9 22V10l7 7 7-7v12"/></svg></span>
    <div class="bot-body">
      <div class="safety" hidden></div>
      <div class="md"><span class="typing"><i></i><i></i><i></i></span></div>
      <div class="msg-foot" hidden>
        <div class="badges"></div>
        <button class="mini-btn copy-btn" type="button">Copy</button>
      </div>
      <details class="sources" hidden><summary></summary><ol class="source-list"></ol></details>
    </div>`;
  el.messages.appendChild(div);
  return div;
}

const ROUTE_LABEL = {
  cache: "Cached", greeting: "Instant", crisis: "Support", no_context: "No match", rag: "Fresh", interrupted: "Stopped",
};

function badgeHtml({ route, cached, cache_kind, latency_ms, usage, tokens_saved }) {
  const b = [];
  if (cached) b.push(`<span class="badge badge-cache" title="Served from the ${cache_kind || "semantic"} cache, no LLM call">⚡ Cached${tokens_saved ? ` · saved ~${tokens_saved} tokens` : " · 0 tokens"}</span>`);
  else if (route === "rag") {
    const t = (usage?.prompt_tokens || 0) + (usage?.completion_tokens || 0);
    b.push(`<span class="badge badge-fresh">Fresh answer${t ? ` · ${t} tokens` : ""}</span>`);
  } else if (route) b.push(`<span class="badge">${ROUTE_LABEL[route] || route} · no LLM call</span>`);
  if (latency_ms) b.push(`<span class="badge">${latency_ms < 1000 ? latency_ms + " ms" : (latency_ms / 1000).toFixed(1) + " s"}</span>`);
  return b.join("");
}

function fillAssistant(node, { content, sources = [], safety_notice, meta = {} }) {
  node.querySelector(".md").innerHTML = renderMarkdown(content);
  node.dataset.raw = content;
  const safety = node.querySelector(".safety");
  if (safety_notice) { safety.textContent = safety_notice; safety.hidden = false; }
  renderSources(node, sources);
  const foot = node.querySelector(".msg-foot");
  foot.querySelector(".badges").innerHTML = badgeHtml(meta);
  foot.hidden = false;
}

function renderSources(node, sources) {
  const det = node.querySelector(".sources");
  if (!sources?.length) { det.hidden = true; return; }
  const pages = [...new Set(sources.map((s) => s.page).filter(Boolean))];
  det.querySelector("summary").innerHTML =
    `<span>${sources.length} source${sources.length > 1 ? "s" : ""}</span>${pages.length ? `<span class="muted">· p. ${pages.slice(0, 4).join(", ")}${pages.length > 4 ? "…" : ""}</span>` : ""}`;
  det.querySelector(".source-list").innerHTML = sources.map((s) => `
    <li id="${node.dataset.uid}-src-${s.n}">
      <div class="source-head"><span class="source-n">${s.n}</span><strong>${escapeHtml(s.source)}</strong>${s.page ? `<span class="muted">page ${s.page}</span>` : ""}<span class="score" title="Cosine similarity">${Math.round(s.score * 100)}% match</span></div>
      <p>${escapeHtml(s.excerpt)}</p>
    </li>`).join("");
  det.hidden = false;
}

let uidCounter = 0;
function newAssistant() {
  const node = assistantBubble();
  node.dataset.uid = `m${++uidCounter}`;
  return node;
}

el.messages.addEventListener("click", async (e) => {
  const cite = e.target.closest(".cite");
  if (cite) {
    const msg = cite.closest(".msg-bot");
    const det = msg.querySelector(".sources");
    if (det.hidden) return;
    det.open = true;
    const li = msg.querySelector(`#${msg.dataset.uid}-src-${cite.dataset.ref}`);
    if (li) { li.scrollIntoView({ behavior: "smooth", block: "nearest" }); li.classList.add("flash-src"); setTimeout(() => li.classList.remove("flash-src"), 1200); }
    return;
  }
  const copy = e.target.closest(".copy-btn");
  if (copy) {
    try { await navigator.clipboard.writeText(copy.closest(".msg-bot").dataset.raw || ""); copy.textContent = "Copied"; }
    catch { copy.textContent = "Copy failed"; }
    setTimeout(() => (copy.textContent = "Copy"), 1500);
  }
  const sug = e.target.closest(".suggestion");
  if (sug) { el.prompt.value = sug.dataset.prompt; updateComposer(); send(); }
});

async function openConversation(id, push = false) {
  try {
    const res = await api(`/api/conversations/${encodeURIComponent(id)}`);
    const data = await res.json();
    state.conversationId = data.conversation.id;
    el.messages.querySelectorAll(".msg").forEach((n) => n.remove());
    el.empty.hidden = data.messages.length > 0;
    for (const m of data.messages) {
      if (m.role === "user") userBubble(m.content);
      else fillAssistant(newAssistant(), { content: m.content, sources: m.sources, safety_notice: m.safety_notice, meta: m });
    }
    setHeader(data.conversation.title);
    if (push) history.pushState({ id }, "", `/chat/${encodeURIComponent(id)}`);
    renderHistory();
    scrollToBottom(true);
  } catch (e) {
    if (e.message !== "auth") { toast("That conversation could not be opened.", "error"); resetChat(); }
  }
}

window.addEventListener("popstate", () => {
  const m = location.pathname.match(/^\/chat\/([\w-]+)$/);
  m ? openConversation(m[1]) : resetChat();
});

// ── Sending & streaming ──────────────────────────────────────────────────
function setStreaming(on) {
  state.streaming = on;
  el.send.hidden = on;
  el.stop.hidden = !on;
  el.prompt.disabled = on;
  if (!on) { el.prompt.disabled = false; el.prompt.focus(); updateComposer(); }
}

async function send() {
  const text = el.prompt.value.trim();
  if (!text || state.streaming) return;
  el.empty.hidden = true;
  userBubble(text);
  el.prompt.value = "";
  updateComposer();
  const node = newAssistant();
  scrollToBottom(true);
  setStreaming(true);

  const controller = new AbortController();
  state.controller = controller;
  let content = "", meta = {}, renderQueued = false, finished = false;
  const render = () => {
    renderQueued = false;
    if (finished) return;
    node.querySelector(".md").innerHTML = renderMarkdown(content) + '<span class="caret"></span>';
    scrollToBottom();
  };

  try {
    const res = await api("/api/chat", {
      method: "POST", signal: controller.signal,
      body: { message: text, conversation_id: state.conversationId },
    });
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buf = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      let idx;
      while ((idx = buf.indexOf("\n\n")) !== -1) {
        const frame = buf.slice(0, idx);
        buf = buf.slice(idx + 2);
        if (!frame.startsWith("data: ")) continue;
        const ev = JSON.parse(frame.slice(6));
        if (ev.type === "conversation") {
          if (ev.is_new) {
            state.conversationId = ev.id;
            history.replaceState({ id: ev.id }, "", `/chat/${encodeURIComponent(ev.id)}`);
            setHeader(ev.title);
            state.conversations.unshift({ id: ev.id, title: ev.title, updated_at: new Date().toISOString(), message_count: 1 });
            renderHistory();
          }
        } else if (ev.type === "meta") {
          meta = ev;
          if (ev.safety_notice) { const s = node.querySelector(".safety"); s.textContent = ev.safety_notice; s.hidden = false; }
          renderSources(node, ev.sources);
        } else if (ev.type === "token") {
          content += ev.text;
          if (!renderQueued) { renderQueued = true; requestAnimationFrame(render); }
        } else if (ev.type === "done") {
          finished = true;
          fillAssistant(node, { content, sources: meta.sources, safety_notice: meta.safety_notice,
                                meta: { ...ev, cached: meta.cached, cache_kind: meta.cache_kind } });
        } else if (ev.type === "error") {
          finished = true;
          node.querySelector(".md").innerHTML = `<p class="error-text">${escapeHtml(ev.message)}</p>`;
        }
      }
    }
  } catch (e) {
    finished = true;
    if (e.name === "AbortError") {
      fillAssistant(node, { content: content || "_Stopped._", sources: meta.sources, meta: { route: "interrupted" } });
    } else if (e.message !== "auth") {
      node.querySelector(".md").innerHTML = `<p class="error-text">${escapeHtml(e.message)}</p>`;
    }
  } finally {
    finished = true;
    node.querySelector(".caret")?.remove();
    state.controller = null;
    setStreaming(false);
    loadHistory(el.search.value.trim());
  }
}

el.form.addEventListener("submit", (e) => { e.preventDefault(); send(); });
el.stop.addEventListener("click", () => state.controller?.abort());

function updateComposer() {
  el.prompt.style.height = "auto";
  el.prompt.style.height = Math.min(el.prompt.scrollHeight, 220) + "px";
  const n = el.prompt.value.length;
  el.send.disabled = !el.prompt.value.trim();
  el.charCount.textContent = n > 1200 ? `${n}/1500` : "";
}
el.prompt.addEventListener("input", updateComposer);
el.prompt.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); }
});

// ── Conversation actions ─────────────────────────────────────────────────
el.newChat.addEventListener("click", () => { if (!state.streaming) { resetChat(); closeSidebar(); } });

el.rename.addEventListener("click", async () => {
  const title = await modal({ title: "Rename conversation", input: el.title.textContent, confirmLabel: "Save" });
  if (!title) return;
  try {
    await api(`/api/conversations/${encodeURIComponent(state.conversationId)}`, { method: "PATCH", body: { title } });
    setHeader(title);
    const c = state.conversations.find((x) => x.id === state.conversationId);
    if (c) c.title = title;
    renderHistory();
    toast("Conversation renamed");
  } catch (e) { toast(e.message, "error"); }
});

el.del.addEventListener("click", async () => {
  const ok = await modal({ title: "Delete this conversation?", text: "It will be permanently removed from your history.", confirmLabel: "Delete", danger: true });
  if (!ok) return;
  try {
    await api(`/api/conversations/${encodeURIComponent(state.conversationId)}`, { method: "DELETE" });
    state.conversations = state.conversations.filter((c) => c.id !== state.conversationId);
    resetChat();
    toast("Conversation deleted");
  } catch (e) { toast(e.message, "error"); }
});

// ── Layout & shortcuts ───────────────────────────────────────────────────
function openSidebar() { el.sidebar.classList.add("open"); el.scrim.hidden = false; }
function closeSidebar() { el.sidebar.classList.remove("open"); el.scrim.hidden = true; }
el.openSidebar.addEventListener("click", openSidebar);
el.scrim.addEventListener("click", closeSidebar);

document.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); openSidebar(); el.search.focus(); }
  if (e.key === "Escape") closeSidebar();
});

// ── Boot ─────────────────────────────────────────────────────────────────
loadHistory();
if (state.conversationId) openConversation(state.conversationId);
else el.prompt.focus();
updateComposer();
