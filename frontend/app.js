(() => {
  "use strict";

  const STORAGE_CHATS = "gini_frontend_chats_v1";
  const STORAGE_ACTIVE = "gini_frontend_active_v1";
  const STORAGE_SETTINGS = "gini_frontend_settings_v1";
  const STORAGE_THEME = "gini_frontend_theme_v1";
  const STORAGE_AUTH_USER = "gini_frontend_auth_user_v1";
  const STORAGE_LAST_GUEST_ID = "gini_last_guest_id_v1";

  const defaultApiBase =
    window.location.protocol === "file:" ? "http://127.0.0.1:8000" : "/api";

  function defaultUserId() {
    const key = "gini_frontend_uid_v1";
    let uid = localStorage.getItem(key);
    if (!uid) {
      const rand =
        (window.crypto?.randomUUID?.() || Math.random().toString(36).slice(2) + Date.now().toString(36))
          .replace(/-/g, "")
          .slice(0, 10);
      uid = "user_" + rand;
      localStorage.setItem(key, uid);
    }
    return uid;
  }

  const state = {
    chats: [],
    activeId: null,
    streaming: false,
    abortCtrl: null,
    activeRequestId: null,
    audioPlayer: null,
    auth: {
      user: null,
    },
    settings: {
      apiBase: defaultApiBase,
      userId: "",
      stream: true,
    },
  };

  // ── DOM References ───────────────────────────────────────────────────────
  const $ = (id) => document.getElementById(id);
  const appShell = $("appShell");
  const sidebarBackdrop = $("sidebarBackdrop");
  const collapseSidebarBtn = $("collapseSidebarBtn");
  const openSidebarBtn = $("openSidebarBtn");
  const newChatBtn = $("newChatBtn");
  const chatList = $("chatList");
  const openMemoryBtn = $("openMemoryBtn");
  const openSettingsBtn = $("openSettingsBtn");
  const themeToggleBtn = $("themeToggleBtn");
  const chatScroll = $("chatScroll");
  const emptyState = $("emptyState");
  const emptyGreeting = $("emptyGreeting");
  const promptGrid = $("promptGrid");
  const messagesEl = $("messages");
  const promptInput = $("promptInput");
  const sendBtn = $("sendBtn");
  const micBtn = $("micBtn");
  const memoryModal = $("memoryModal");
  const memoryUserLabel = $("memoryUserLabel");
  const memoryList = $("memoryList");
  const localDocsInfo = $("localDocsInfo");
  const clearMemoryBtn = $("clearMemoryBtn");
  const openAuthBtn = $("openAuthBtn");
  const logoutBtn = $("logoutBtn");
  const accountAvatar = $("accountAvatar");
  const accountName = $("accountName");
  const accountSub = $("accountSub");
  const guestBanner = $("guestBanner");
  const guestBannerText = $("guestBannerText");
  const guestLoginBtn = $("guestLoginBtn");
  const guestSignupBtn = $("guestSignupBtn");
  const guestDismissBtn = $("guestDismissBtn");
  let guestBannerDismissed = false;
  const settingsModal = $("settingsModal");
  const settingsForm = $("settingsForm");
  const settingApiBase = $("settingApiBase");
  const settingUserId = $("settingUserId");
  const settingStream = $("settingStream");

  // ── Initialization ───────────────────────────────────────────────────────
  function init() {
    loadTheme();
    loadSettings();
    loadAuth();
    loadChats();
    setGreeting();
    bindEvents();
    renderAccount();
    renderChatList();
    renderMessages();
    verifyOrPromptAuth();
    setInterval(setGreeting, 60_000);
  }

  function getTimeGreeting(hour) {
    if (hour >= 5 && hour < 12) return "Good morning";
    if (hour >= 12 && hour < 17) return "Good afternoon";
    if (hour >= 17 && hour < 21) return "Good evening";
    return "Hey night owl";
  }

  function setGreeting() {
    const h = new Date().getHours();
    const part = getTimeGreeting(h);
    const u = state.auth.user;
    const uname = u && u.name ? u.name.trim() : "";
    emptyGreeting.textContent = uname ? `${part}, ${uname}.` : `${part}. How can I help?`;
  }

  function loadTheme() {
    const saved = localStorage.getItem(STORAGE_THEME);
    const theme =
      saved ||
      (window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light");
    document.documentElement.setAttribute("data-theme", theme);
  }

  function toggleTheme() {
    const cur = document.documentElement.getAttribute("data-theme") || "light";
    const next = cur === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    localStorage.setItem(STORAGE_THEME, next);
  }

  function loadSettings() {
    const fallbackUid = defaultUserId();
    state.settings.userId = fallbackUid;
    try {
      const raw = JSON.parse(localStorage.getItem(STORAGE_SETTINGS) || "null");
      if (raw && typeof raw === "object") {
        state.settings = {
          apiBase: (raw.apiBase || defaultApiBase).trim(),
          userId: (raw.userId || fallbackUid).trim(),
          stream: raw.stream !== false,
        };
      }
    } catch {
      // ignore corrupted storage
    }
  }

  function saveSettings() {
    localStorage.setItem(STORAGE_SETTINGS, JSON.stringify(state.settings));
  }

  function chatsStorageKey(uid = activeUserId()) {
    return `${STORAGE_CHATS}_${uid}`;
  }

  function activeChatStorageKey(uid = activeUserId()) {
    return `${STORAGE_ACTIVE}_${uid}`;
  }

  function loadChats(uid = activeUserId()) {
    // Clear legacy un-scoped shared cache so users never see another user's chats
    localStorage.removeItem(STORAGE_CHATS);
    localStorage.removeItem(STORAGE_ACTIVE);
    state.chats = [];
    state.activeId = null;
    try {
      const raw = JSON.parse(localStorage.getItem(chatsStorageKey(uid)) || "[]");
      if (Array.isArray(raw)) state.chats = raw;
    } catch {
      state.chats = [];
    }
    const savedActive = localStorage.getItem(activeChatStorageKey(uid));
    if (savedActive && state.chats.some((c) => c.id === savedActive)) {
      state.activeId = savedActive;
    } else if (state.chats.length > 0) {
      state.activeId = state.chats[0].id;
    } else {
      createChat(false);
    }
  }

  function persistChats(uid = activeUserId()) {
    localStorage.setItem(chatsStorageKey(uid), JSON.stringify(state.chats.slice(0, 40)));
    if (state.activeId) {
      localStorage.setItem(activeChatStorageKey(uid), state.activeId);
    }
  }

  function activeChat() {
    return state.chats.find((c) => c.id === state.activeId) || null;
  }

  function createChat(render = true) {
    if (state.streaming) stopGeneration();
    const chat = {
      id: "c_" + Date.now().toString(36) + Math.random().toString(36).slice(2, 6),
      title: "New chat",
      sessionId: null,
      messages: [],
      updatedAt: Date.now(),
    };
    state.chats.unshift(chat);
    state.activeId = chat.id;
    persistChats();
    if (render) {
      renderChatList();
      renderMessages();
      closeMobileSidebar();
      promptInput.focus();
    }
    return chat;
  }

  function deleteChat(id) {
    if (state.streaming && state.activeId === id) stopGeneration();
    const removed = state.chats.find((c) => c.id === id);
    if (removed?.sessionId) {
      fetch(apiUrl(`/chats/${encodeURIComponent(removed.sessionId)}`), {
        method: "DELETE",
        credentials: "same-origin",
        headers: apiHeaders(),
      }).catch(() => {});
    }
    state.chats = state.chats.filter((c) => c.id !== id);
    if (state.activeId === id) {
      state.activeId = state.chats[0]?.id || null;
    }
    if (!state.activeId) {
      createChat(false);
    }
    persistChats();
    renderChatList();
    renderMessages();
  }

  // ── API Helpers ──────────────────────────────────────────────────────────
  function apiUrl(path) {
    const base = (state.settings.apiBase || defaultApiBase).replace(/\/+$/, "");
    return `${base}${path}`;
  }

  function apiHeaders(extra = {}) {
    return { ...extra };
  }

  function activeUserId() {
    return state.auth.user?.id || state.settings.userId || defaultUserId();
  }

  // ── Passwordless Auth (OTP, Passkeys, HttpOnly Opaque Cookie) ────────────
  function loadAuth() {
    // Cleanup legacy token storage if present; real session lives in HttpOnly cookie.
    localStorage.removeItem("gini_frontend_auth_token_v1");
    try {
      state.auth.user = JSON.parse(localStorage.getItem(STORAGE_AUTH_USER) || "null");
    } catch {
      state.auth.user = null;
    }
  }

  function saveAuthUser(user) {
    const prevUid = activeUserId();
    state.auth.user = user || null;
    if (user) {
      localStorage.setItem(STORAGE_AUTH_USER, JSON.stringify(user));
    } else {
      localStorage.removeItem(STORAGE_AUTH_USER);
    }
    const nextUid = activeUserId();
    if (prevUid !== nextUid) {
      loadChats(nextUid);
      renderChatList();
      renderMessages();
    }
    renderAccount();
    setGreeting();
  }

  async function syncChatsFromServer(uid) {
    if (!uid || state.streaming) return;
    try {
      const res = await fetch(apiUrl("/chats"), {
        credentials: "same-origin",
        headers: apiHeaders(),
      });
      if (!res.ok) return;
      const data = await res.json().catch(() => null);
      const serverChats = Array.isArray(data?.chats) ? data.chats : null;
      if (!serverChats || uid !== activeUserId()) return;

      const bySession = new Map();
      for (const localChat of state.chats) {
        if (localChat.sessionId) bySession.set(localChat.sessionId, localChat);
      }

      const merged = serverChats.map((sc) => {
        const existing = bySession.get(sc.session_id);
        return {
          id: existing?.id || `c_${sc.session_id}`,
          title: sc.title || existing?.title || "New chat",
          sessionId: sc.session_id,
          messages: Array.isArray(sc.messages) ? sc.messages : [],
          updatedAt: Date.parse(sc.updated_at || "") || Date.now(),
        };
      });

      const emptyDrafts = state.chats.filter((c) => !c.sessionId && c.messages.length === 0);
      if (merged.length > 0) {
        const curActive = activeChat();
        state.chats = [...emptyDrafts.slice(0, 1), ...merged];
        if (!curActive || !state.chats.some((c) => c.id === state.activeId)) {
          state.activeId = merged[0].id;
        }
      } else if (state.chats.length === 0) {
        createChat(false);
      }
      persistChats(uid);
      renderChatList();
      renderMessages();
    } catch {
      // stay with scoped local cache when offline
    }
  }

  function renderAccount() {
    const u = state.auth.user;
    if (!u) {
      accountAvatar.textContent = "G";
      accountName.textContent = "Sign in";
      accountSub.textContent = "Continue with Google";
      logoutBtn.hidden = true;
      if (guestBanner) guestBanner.hidden = true;
    } else if (u.is_guest) {
      const label = (u.name || "Guest").trim();
      accountAvatar.textContent = label.charAt(0).toUpperCase() || "G";
      accountName.textContent = label;
      accountSub.textContent = "Guest · Log in or sign up";
      logoutBtn.hidden = false;
      if (guestBanner) {
        if (guestBannerText) {
          guestBannerText.textContent =
            `Hi ${label}, you're using GINI as a Guest. Kindly log in or sign up to transfer & save your chats permanently.`;
        }
        guestBanner.hidden = guestBannerDismissed;
      }
    } else {
      const label = u.name || u.email || u.phone || "Account";
      accountAvatar.textContent = label.trim().charAt(0).toUpperCase() || "U";
      accountName.textContent = label;
      accountSub.textContent = u.email || u.phone || "Signed in";
      logoutBtn.hidden = false;
      if (guestBanner) guestBanner.hidden = true;
    }
  }

  function goToAuthPage(path = "login.html") {
    window.location.href = path;
  }

  async function verifyOrPromptAuth() {
    const params = new URLSearchParams(window.location.search);
    const urlError = params.get("auth_error");
    if (urlError) {
      goToAuthPage(`login.html?auth_error=${encodeURIComponent(urlError)}`);
      return;
    }
    if (params.get("migrated") === "1") {
      history.replaceState({}, "", window.location.pathname);
    }
    try {
      const res = await fetch(apiUrl("/auth/me"), { credentials: "same-origin" });
      if (res.ok) {
        const data = await res.json();
        if (data?.user) {
          if (data.user.is_guest) {
            localStorage.setItem(STORAGE_LAST_GUEST_ID, data.user.id);
          } else {
            const oldGuest = localStorage.getItem(STORAGE_LAST_GUEST_ID);
            if (oldGuest && oldGuest !== data.user.id) {
              localStorage.removeItem(chatsStorageKey(oldGuest));
              localStorage.removeItem(activeChatStorageKey(oldGuest));
              localStorage.removeItem(STORAGE_LAST_GUEST_ID);
            }
          }
          saveAuthUser(data.user);
          if (data.user.needs_username) {
            goToAuthPage("login.html?step=username");
            return;
          }
          await syncChatsFromServer(data.user.id);
          return;
        }
      }
      if (res.status === 401) {
        saveAuthUser(null);
        goToAuthPage("login.html");
      }
    } catch {
      if (!state.auth.user) goToAuthPage("login.html");
    }
  }

  async function logoutUser() {
    const prev = state.auth.user;
    if (prev?.is_guest && prev?.id) {
      localStorage.removeItem(chatsStorageKey(prev.id));
      localStorage.removeItem(activeChatStorageKey(prev.id));
    }
    state.chats = [];
    state.activeId = null;
    try {
      await fetch(apiUrl("/auth/logout"), {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      });
    } catch {
      // ignore network error while logging out locally
    }
    saveAuthUser(null);
    goToAuthPage("login.html");
  }

  // ── Rendering ────────────────────────────────────────────────────────────
  function renderChatList() {
    chatList.innerHTML = "";
    for (const chat of state.chats) {
      const row = document.createElement("div");
      row.className = "chat-item" + (chat.id === state.activeId ? " active" : "");

      const titleBtn = document.createElement("button");
      titleBtn.className = "chat-item-title";
      titleBtn.textContent = chat.title || "New chat";
      titleBtn.addEventListener("click", () => {
        if (state.streaming) stopGeneration();
        state.activeId = chat.id;
        persistChats();
        renderChatList();
        renderMessages();
        closeMobileSidebar();
      });

      const delBtn = document.createElement("button");
      delBtn.className = "chat-item-del";
      delBtn.title = "Delete chat";
      delBtn.setAttribute("aria-label", "Delete chat");
      delBtn.textContent = "✕";
      delBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        deleteChat(chat.id);
      });

      row.append(titleBtn, delBtn);
      chatList.appendChild(row);
    }
  }

  function renderMessages() {
    const chat = activeChat();
    messagesEl.innerHTML = "";
    if (!chat || chat.messages.length === 0) {
      emptyState.hidden = false;
      return;
    }
    emptyState.hidden = true;
    chat.messages.forEach((msg, idx) => {
      const isLast = idx === chat.messages.length - 1;
      messagesEl.appendChild(buildMessageNode(msg, isLast));
    });
    window.GINILogo?.mountAll(messagesEl);
    scrollToBottom();
  }

  function buildMessageNode(msg, isLast) {
    const wrap = document.createElement("div");
    const statusCls = msg.role === "assistant" && msg.pending ? (msg.content ? " is-streaming" : " is-thinking") : "";
    wrap.className = `msg ${msg.role === "user" ? "msg-user" : "msg-ai"}${statusCls}`;
    wrap.dataset.msgId = msg.id;

    if (msg.role === "user") {
      const bubble = document.createElement("div");
      bubble.className = "msg-bubble";
      bubble.textContent = msg.content;
      wrap.appendChild(bubble);
      return wrap;
    }

    const row = document.createElement("div");
    row.className = "msg-ai-row";

    const avatar = document.createElement("div");
    avatar.className = "ai-avatar";
    avatar.setAttribute("data-gini-logo", "avatar");
    avatar.setAttribute("data-logo-mode", msg.pending ? (msg.content ? "streaming" : "thinking") : "idle");
    avatar.setAttribute("aria-hidden", "true");

    const contentWrap = document.createElement("div");
    contentWrap.className = "ai-content-wrap";

    const prose = document.createElement("div");
    prose.className = "ai-prose";

    if (msg.pending && !msg.content) {
      prose.innerHTML =
        '<div class="gini-thinking-pill" role="status" aria-label="GINI is thinking"><span class="gini-thinking-mark" data-gini-logo="thinking" data-logo-mode="thinking" aria-hidden="true"></span><span class="gini-thinking-label">Thinking…</span></div>';
    } else {
      prose.innerHTML = renderMarkdown(msg.content || "");
      attachCodeCopyHandlers(prose);
    }

    contentWrap.appendChild(prose);

    if (msg.error) {
      const errEl = document.createElement("div");
      errEl.className = "msg-error";
      errEl.textContent = msg.error;
      contentWrap.appendChild(errEl);
    }

    if (!msg.pending) {
      const metaBar = document.createElement("div");
      metaBar.className = "msg-meta-bar";

      const actions = document.createElement("div");
      actions.className = "msg-actions";

      const copyBtn = document.createElement("button");
      copyBtn.className = "msg-action-btn";
      copyBtn.innerHTML =
        '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2"></rect><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"></path></svg><span>Copy</span>';
      copyBtn.addEventListener("click", async () => {
        await navigator.clipboard?.writeText(msg.content || "");
        const lbl = copyBtn.querySelector("span");
        if (lbl) lbl.textContent = "Copied";
        setTimeout(() => {
          if (lbl) lbl.textContent = "Copy";
        }, 1400);
      });
      actions.appendChild(copyBtn);

      const speakBtn = document.createElement("button");
      speakBtn.className = "msg-action-btn";
      speakBtn.innerHTML =
        '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"></polygon><path d="M15.54 8.46a5 5 0 0 1 0 7.07"></path></svg><span>Speak</span>';
      speakBtn.addEventListener("click", () => speakText(msg.content || "", speakBtn));
      actions.appendChild(speakBtn);

      if (isLast) {
        const regenBtn = document.createElement("button");
        regenBtn.className = "msg-action-btn";
        regenBtn.innerHTML =
          '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="23 4 23 10 17 10"></polyline><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"></path></svg><span>Regenerate</span>';
        regenBtn.addEventListener("click", () => regenerateLast());
        actions.appendChild(regenBtn);
      }

      metaBar.appendChild(actions);
      contentWrap.appendChild(metaBar);
    }

    row.append(avatar, contentWrap);
    wrap.appendChild(row);
    return wrap;
  }

  function updateStreamingNode(msg) {
    const msgWrap = messagesEl.querySelector(`[data-msg-id="${msg.id}"]`);
    if (!msgWrap) return;
    if (msgWrap.classList.contains("is-thinking")) {
      msgWrap.classList.remove("is-thinking");
      msgWrap.classList.add("is-streaming");
      const avatar = msgWrap.querySelector(".ai-avatar");
      if (avatar) window.GINILogo?.setMode(avatar, "streaming");
    }
    const node = msgWrap.querySelector(".ai-prose");
    if (!node) return;
    node.innerHTML = renderMarkdown(msg.content || "");
    attachCodeCopyHandlers(node);
    scrollToBottom();
  }

  function scrollToBottom() {
    chatScroll.scrollTop = chatScroll.scrollHeight;
  }

  // ── Safe Minimal Markdown Renderer ───────────────────────────────────────
  function escapeHtml(str) {
    return str
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function renderInline(text) {
    let html = escapeHtml(text);
    html = html.replace(/`([^`]+)`/g, "<code>$1</code>");
    html = html.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    html = html.replace(/\*([^*]+)\*/g, "<em>$1</em>");
    html = html.replace(
      /\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g,
      '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>',
    );
    return html;
  }

  function renderMarkdown(md) {
    if (!md) return "";
    const parts = [];
    const fenceRe = /```([a-zA-Z0-9_-]*)\n?([\s\S]*?)```/g;
    let lastIndex = 0;
    let match;

    while ((match = fenceRe.exec(md)) !== null) {
      if (match.index > lastIndex) {
        parts.push({ type: "text", value: md.slice(lastIndex, match.index) });
      }
      parts.push({ type: "code", lang: match[1] || "code", value: match[2].replace(/\n$/, "") });
      lastIndex = fenceRe.lastIndex;
    }
    if (lastIndex < md.length) {
      parts.push({ type: "text", value: md.slice(lastIndex) });
    }

    return parts
      .map((part) => {
        if (part.type === "code") {
          const lang = escapeHtml(part.lang);
          const code = escapeHtml(part.value);
          return (
            `<div class="code-block">` +
            `<div class="code-header"><span>${lang}</span>` +
            `<button type="button" class="copy-code-btn">Copy</button></div>` +
            `<pre><code>${code}</code></pre></div>`
          );
        }
        return renderTextBlocks(part.value);
      })
      .join("");
  }

  function renderTextBlocks(text) {
    const lines = text.replace(/\r\n/g, "\n").split("\n");
    const out = [];
    let listType = null;
    let para = [];

    const flushPara = () => {
      if (para.length > 0) {
        out.push(`<p>${renderInline(para.join("<br>"))}</p>`);
        para = [];
      }
    };
    const flushList = () => {
      if (listType) {
        out.push(`</${listType}>`);
        listType = null;
      }
    };

    for (const line of lines) {
      const trimmed = line.trim();
      if (!trimmed) {
        flushPara();
        flushList();
        continue;
      }
      const heading = trimmed.match(/^(#{1,3})\s+(.+)$/);
      if (heading) {
        flushPara();
        flushList();
        const lvl = heading[1].length;
        out.push(`<h${lvl}>${renderInline(heading[2])}</h${lvl}>`);
        continue;
      }
      const quote = trimmed.match(/^>\s?(.*)$/);
      if (quote) {
        flushPara();
        flushList();
        out.push(`<blockquote>${renderInline(quote[1])}</blockquote>`);
        continue;
      }
      const ul = trimmed.match(/^[-*]\s+(.+)$/);
      if (ul) {
        flushPara();
        if (listType !== "ul") {
          flushList();
          listType = "ul";
          out.push("<ul>");
        }
        out.push(`<li>${renderInline(ul[1])}</li>`);
        continue;
      }
      const ol = trimmed.match(/^\d+\.\s+(.+)$/);
      if (ol) {
        flushPara();
        if (listType !== "ol") {
          flushList();
          listType = "ol";
          out.push("<ol>");
        }
        out.push(`<li>${renderInline(ol[1])}</li>`);
        continue;
      }
      flushList();
      para.push(trimmed);
    }
    flushPara();
    flushList();
    return out.join("");
  }

  function attachCodeCopyHandlers(container) {
    container.querySelectorAll(".copy-code-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const code = btn.closest(".code-block")?.querySelector("code")?.textContent || "";
        await navigator.clipboard?.writeText(code);
        btn.textContent = "Copied";
        setTimeout(() => (btn.textContent = "Copy"), 1400);
      });
    });
  }

  // ── Messaging & Streaming ────────────────────────────────────────────────
  async function sendMessage(rawText) {
    const text = (rawText ?? promptInput.value).trim();
    if (!text || state.streaming) return;

    const chat = activeChat() || createChat(false);
    if (chat.messages.length === 0) {
      chat.title = text.length > 42 ? text.slice(0, 42) + "…" : text;
    }

    promptInput.value = "";
    autoGrowInput();
    updateSendButton();

    chat.messages.push({
      id: "m_" + Date.now().toString(36),
      role: "user",
      content: text,
    });

    const aiMsg = {
      id: "m_" + (Date.now() + 1).toString(36),
      role: "assistant",
      content: "",
      source: "",
      model: "",
      pending: true,
      error: null,
    };
    chat.messages.push(aiMsg);
    chat.updatedAt = Date.now();
    persistChats();
    renderChatList();
    renderMessages();

    await generateAssistantReply(chat, aiMsg, text);
  }

  async function regenerateLast() {
    if (state.streaming) return;
    const chat = activeChat();
    if (!chat || chat.messages.length < 2) return;
    const last = chat.messages[chat.messages.length - 1];
    const prev = chat.messages[chat.messages.length - 2];
    if (last.role !== "assistant" || prev.role !== "user") return;

    last.content = "";
    last.source = "";
    last.model = "";
    last.error = null;
    last.pending = true;
    renderMessages();

    await generateAssistantReply(chat, last, prev.content);
  }

  async function generateAssistantReply(chat, aiMsg, promptText) {
    state.streaming = true;
    state.abortCtrl = new AbortController();
    state.activeRequestId = "req_" + Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
    updateSendButton();

    const history = chat.messages
      .filter((m) => (m.role === "user" || m.role === "assistant") && m.content && !m.pending && !m.error)
      .slice(-20)
      .map((m) => ({ role: m.role, content: m.content }));

    const payload = {
      message: promptText,
      messages: history,
      user_id: activeUserId(),
      session_id: chat.sessionId || null,
      request_id: state.activeRequestId,
    };

    try {
      if (state.settings.stream) {
        await runStreamingChat(chat, aiMsg, payload);
      } else {
        await runSingleChat(chat, aiMsg, payload);
      }
    } catch (err) {
      if (err.name === "AbortError") {
        if (!aiMsg.content) aiMsg.content = "_Stopped._";
      } else {
        aiMsg.error = "Unable to generate a response right now. Please try again.";
      }
    } finally {
      aiMsg.pending = false;
      state.streaming = false;
      state.abortCtrl = null;
      state.activeRequestId = null;
      persistChats();
      renderMessages();
      updateSendButton();
    }
  }

  async function runSingleChat(chat, aiMsg, payload) {
    const res = await fetch(apiUrl("/chat"), {
      method: "POST",
      credentials: "same-origin",
      headers: apiHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify(payload),
      signal: state.abortCtrl.signal,
    });
    if (!res.ok) throw new Error(await readErrorDetail(res));
    const data = await res.json();
    aiMsg.content = data.response || "";
    aiMsg.source = data.source || "";
    if (data.session_id) chat.sessionId = data.session_id;
  }

  async function runStreamingChat(chat, aiMsg, payload) {
    const res = await fetch(apiUrl("/chat/stream"), {
      method: "POST",
      credentials: "same-origin",
      headers: apiHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify(payload),
      signal: state.abortCtrl.signal,
    });
    if (!res.ok || !res.body) throw new Error(await readErrorDetail(res));

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      let sepIdx;
      while ((sepIdx = buffer.indexOf("\n\n")) !== -1) {
        const rawEvent = buffer.slice(0, sepIdx);
        buffer = buffer.slice(sepIdx + 2);
        handleSseEvent(rawEvent, chat, aiMsg);
      }
    }
  }

  function handleSseEvent(rawEvent, chat, aiMsg) {
    let eventName = "message";
    const dataLines = [];
    for (const line of rawEvent.split(/\r?\n/)) {
      if (line.startsWith("event:")) eventName = line.slice(6).trim();
      else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
    }
    if (dataLines.length === 0) return;

    let data;
    try {
      data = JSON.parse(dataLines.join("\n"));
    } catch {
      return;
    }

    if (eventName === "meta") {
      aiMsg.source = data.source || "";
      aiMsg.model = data.model || "";
    } else if (eventName === "token") {
      aiMsg.content += data.t || "";
      updateStreamingNode(aiMsg);
    } else if (eventName === "done") {
      if (data.session_id) chat.sessionId = data.session_id;
    } else if (eventName === "error") {
      aiMsg.error = data.detail || "Local model error.";
    }
  }

  async function stopGeneration() {
    if (!state.streaming) return;
    const reqId = state.activeRequestId;
    if (reqId) {
      fetch(apiUrl("/chat/cancel"), {
        method: "POST",
        headers: apiHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ request_id: reqId }),
      }).catch(() => {});
    }
    state.abortCtrl?.abort();
  }

  async function readErrorDetail(res) {
    try {
      const json = await res.json();
      if (json?.detail) return json.detail;
    } catch {
      // ignore
    }
    return `Backend error (HTTP ${res.status})`;
  }

  // ── Audio (Browser Speech Synthesis & Dictation) ─────────────────────────
  function speakText(text, btn) {
    if (!text || !("speechSynthesis" in window)) return;
    const lbl = btn.querySelector("span");
    const orig = lbl ? lbl.textContent : btn.textContent;
    if (lbl) lbl.textContent = "Speaking…";
    else btn.textContent = "Speaking…";
    window.speechSynthesis.cancel();
    const utt = new SpeechSynthesisUtterance(text);
    const resetLabel = () => {
      if (lbl) lbl.textContent = orig;
      else btn.textContent = orig;
    };
    utt.onend = resetLabel;
    utt.onerror = resetLabel;
    window.speechSynthesis.speak(utt);
  }

  function setupMic() {
    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRec) {
      micBtn.style.display = "none";
      return;
    }
    let rec = null;
    micBtn.addEventListener("click", () => {
      if (rec) {
        rec.stop();
        return;
      }
      rec = new SpeechRec();
      rec.lang = "en-IN";
      rec.interimResults = false;
      micBtn.classList.add("recording");
      rec.onresult = (e) => {
        const transcript = e.results?.[0]?.[0]?.transcript || "";
        if (transcript) {
          promptInput.value = (promptInput.value + " " + transcript).trim();
          autoGrowInput();
          updateSendButton();
        }
      };
      rec.onend = () => {
        micBtn.classList.remove("recording");
        rec = null;
      };
      rec.onerror = () => {
        micBtn.classList.remove("recording");
        rec = null;
      };
      rec.start();
    });
  }

  // ── Memory & Settings Modals ─────────────────────────────────────────────
  async function openMemoryModal() {
    const uid = activeUserId();
    memoryUserLabel.textContent = state.auth.user?.name ? `${state.auth.user.name} (${uid})` : uid;
    memoryList.innerHTML = '<div class="modal-note">Loading…</div>';
    localDocsInfo.textContent = "";
    memoryModal.hidden = false;
    try {
      const [memRes, docsRes] = await Promise.all([
        fetch(apiUrl(`/memory/${encodeURIComponent(uid)}`), {
          credentials: "same-origin",
          headers: apiHeaders(),
        }),
        fetch(apiUrl("/docs/local"), {
          credentials: "same-origin",
          headers: apiHeaders(),
        }).catch(() => null),
      ]);
      if (!memRes.ok) throw new Error(`HTTP ${memRes.status}`);
      const items = await memRes.json();
      if (!Array.isArray(items) || items.length === 0) {
        memoryList.innerHTML = '<div class="modal-note">No saved memories yet.</div>';
      } else {
        memoryList.innerHTML = "";
        for (const item of items) {
          const card = document.createElement("div");
          card.className = "memory-card";
          card.innerHTML = `
            <div class="memory-card-top">
              <span>${escapeHtml(item.category || "fact")} · ${escapeHtml(item.topic || "")}</span>
            </div>
            <div class="memory-card-val">${escapeHtml(item.value || "")}</div>
          `;
          memoryList.appendChild(card);
        }
      }
      if (docsRes && docsRes.ok) {
        const docsData = await docsRes.json();
        const names = (docsData.documents || []).map((d) => d.name);
        localDocsInfo.textContent = names.length
          ? `Local docs indexed (${names.length}): ${names.join(", ")}`
          : "Local docs indexed: none (add .md or .txt files to server/data/documents/)";
      }
    } catch {
      memoryList.innerHTML =
        '<div class="modal-note">Could not load memories (local server offline).</div>';
    }
  }

  async function clearMemories() {
    const uid = activeUserId();
    try {
      const res = await fetch(apiUrl(`/memory/${encodeURIComponent(uid)}`), {
        method: "DELETE",
        credentials: "same-origin",
        headers: apiHeaders(),
      });
      if (res.ok) {
        await openMemoryModal();
      }
    } catch {
      // ignore if offline
    }
  }

  function openSettingsModal() {
    settingApiBase.value = state.settings.apiBase;
    settingUserId.value = activeUserId();
    settingUserId.disabled = Boolean(state.auth.user?.id);
    settingStream.checked = state.settings.stream;
    settingsModal.hidden = false;
  }

  // ── UI Helpers & Events ──────────────────────────────────────────────────
  function autoGrowInput() {
    promptInput.style.height = "auto";
    promptInput.style.height = Math.min(promptInput.scrollHeight, 180) + "px";
  }

  function updateSendButton() {
    if (state.streaming) {
      sendBtn.disabled = false;
      sendBtn.classList.add("streaming");
      sendBtn.title = "Stop generating";
      sendBtn.setAttribute("aria-label", "Stop generating");
    } else {
      sendBtn.disabled = !promptInput.value.trim();
      sendBtn.classList.remove("streaming");
      sendBtn.title = "Send message";
      sendBtn.setAttribute("aria-label", "Send message");
    }
  }

  function closeMobileSidebar() {
    appShell.classList.remove("sidebar-open-mobile");
  }

  function bindEvents() {
    collapseSidebarBtn.addEventListener("click", () => {
      if (window.innerWidth <= 768) closeMobileSidebar();
      else appShell.classList.add("sidebar-collapsed");
    });
    openSidebarBtn.addEventListener("click", () => {
      if (window.innerWidth <= 768) appShell.classList.add("sidebar-open-mobile");
      else appShell.classList.remove("sidebar-collapsed");
    });
    sidebarBackdrop.addEventListener("click", closeMobileSidebar);

    newChatBtn.addEventListener("click", () => createChat(true));
    themeToggleBtn.addEventListener("click", toggleTheme);
    openMemoryBtn.addEventListener("click", openMemoryModal);
    clearMemoryBtn.addEventListener("click", clearMemories);
    openSettingsBtn.addEventListener("click", openSettingsModal);
    openAuthBtn.addEventListener("click", () => goToAuthPage("login.html"));
    guestLoginBtn?.addEventListener("click", () => goToAuthPage("login.html"));
    guestSignupBtn?.addEventListener("click", () => goToAuthPage("signup.html"));
    guestDismissBtn?.addEventListener("click", () => {
      guestBannerDismissed = true;
      if (guestBanner) guestBanner.hidden = true;
    });
    logoutBtn.addEventListener("click", logoutUser);

    document.querySelectorAll("[data-close-modal]").forEach((btn) => {
      btn.addEventListener("click", () => {
        $(btn.dataset.closeModal).hidden = true;
      });
    });

    [memoryModal, settingsModal].forEach((backdrop) => {
      backdrop.addEventListener("click", (e) => {
        if (e.target === backdrop) backdrop.hidden = true;
      });
    });

    settingsForm.addEventListener("submit", (e) => {
      e.preventDefault();
      state.settings.apiBase = settingApiBase.value.trim() || defaultApiBase;
      state.settings.userId = settingUserId.value.trim() || defaultUserId();
      state.settings.stream = settingStream.checked;
      saveSettings();
      settingsModal.hidden = true;
    });

    promptGrid.querySelectorAll(".prompt-card").forEach((card) => {
      card.addEventListener("click", () => sendMessage(card.dataset.prompt));
    });

    promptInput.addEventListener("input", () => {
      autoGrowInput();
      updateSendButton();
    });

    promptInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        if (!state.streaming) sendMessage();
      }
    });

    sendBtn.addEventListener("click", () => {
      if (state.streaming) stopGeneration();
      else sendMessage();
    });

    setupMic();
  }

  init();
})();
