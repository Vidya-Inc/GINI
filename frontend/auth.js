(() => {
  "use strict";

  const STORAGE_THEME = "gini_frontend_theme_v1";
  const STORAGE_SETTINGS = "gini_frontend_settings_v1";
  const STORAGE_AUTH_USER = "gini_frontend_auth_user_v1";

  const pageMode = document.body.dataset.authPage === "signup" ? "signup" : "login";
  const defaultApiBase =
    window.location.protocol === "file:" ? "http://127.0.0.1:8000" : "/api";

  const $ = (id) => document.getElementById(id);
  const themeToggleBtn = $("themeToggleBtn");
  const authStep1 = $("authStep1");
  const googleAuthBtn = $("googleAuthBtn");
  const authError = $("authError");

  const usernameSetupForm = $("usernameSetupForm");
  const usernameInput = $("usernameInput");
  const usernameError = $("usernameError");
  const saveUsernameBtn = $("saveUsernameBtn");

  function getApiBase() {
    try {
      const raw = JSON.parse(localStorage.getItem(STORAGE_SETTINGS) || "null");
      if (raw && typeof raw.apiBase === "string" && raw.apiBase.trim()) {
        return raw.apiBase.trim().replace(/\/+$/, "");
      }
    } catch {
      // ignore
    }
    return defaultApiBase;
  }

  function apiUrl(path) {
    return `${getApiBase()}${path}`;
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

  function saveUserAndFinish(user) {
    if (user) {
      localStorage.setItem(STORAGE_AUTH_USER, JSON.stringify(user));
    }
    window.location.replace("/");
  }

  function showStep(step) {
    authStep1.hidden = step !== 1;
    usernameSetupForm.hidden = step !== 2;
    authError.hidden = true;
    usernameError.hidden = true;
    if (step === 2) {
      usernameInput.value = "";
      usernameInput.focus();
    }
  }

  async function checkExistingSession() {
    const params = new URLSearchParams(window.location.search);
    const urlError = params.get("auth_error");
    if (urlError) {
      history.replaceState({}, "", window.location.pathname);
      authError.textContent = urlError;
      authError.hidden = false;
      return;
    }
    if (params.get("step") === "username") {
      showStep(2);
      return;
    }
    try {
      const res = await fetch(apiUrl("/auth/me"), { credentials: "same-origin" });
      if (res.ok) {
        const data = await res.json();
        const user = data?.user;
        if (user && !user.is_guest) {
          if (user.needs_username) {
            showStep(2);
          } else {
            saveUserAndFinish(user);
          }
        }
      }
    } catch {
      // stay on auth page
    }
  }

  async function submitUsernameSetup(e) {
    e.preventDefault();
    usernameError.hidden = true;
    const name = usernameInput.value.trim();
    if (name.length < 2) {
      usernameError.textContent = "Please enter at least 2 characters.";
      usernameError.hidden = false;
      return;
    }
    saveUsernameBtn.disabled = true;
    try {
      const res = await fetch(apiUrl("/auth/profile"), {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        usernameError.textContent = data.detail || "Could not save username.";
        usernameError.hidden = false;
        return;
      }
      saveUserAndFinish(data.user);
    } catch {
      usernameError.textContent = "Server unreachable right now. Please try again.";
      usernameError.hidden = false;
    } finally {
      saveUsernameBtn.disabled = false;
    }
  }

  function bindEvents() {
    themeToggleBtn?.addEventListener("click", toggleTheme);
    googleAuthBtn?.addEventListener("click", () => {
      const target = new URL(apiUrl(`/auth/google/start?mode=${pageMode}`), window.location.href).href;
      if (window.top && window.top !== window.self) {
        try {
          window.top.location.href = target;
          return;
        } catch {
          window.open(target, "_blank", "noopener");
          return;
        }
      }
      window.location.href = target;
    });
    usernameSetupForm?.addEventListener("submit", submitUsernameSetup);
  }

  loadTheme();
  bindEvents();
  checkExistingSession();
})();
