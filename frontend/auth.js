(() => {
  "use strict";

  const STORAGE_THEME = "gini_frontend_theme_v1";
  const STORAGE_SETTINGS = "gini_frontend_settings_v1";
  const STORAGE_AUTH_USER = "gini_frontend_auth_user_v1";
  const STORAGE_LAST_GUEST_ID = "gini_last_guest_id_v1";

  const pageMode = document.body.dataset.authPage === "signup" ? "signup" : "login";
  const defaultApiBase =
    window.location.protocol === "file:" ? "http://127.0.0.1:8000" : "/api";

  const $ = (id) => document.getElementById(id);
  const themeToggleBtn = $("themeToggleBtn");
  const authStep1 = $("authStep1");
  const googleAuthBtn = $("googleAuthBtn");
  const tryGuestBtn = $("tryGuestBtn");
  const authError = $("authError");
  const guestNoticeBanner = $("guestNoticeBanner");

  const guestNameForm = $("guestNameForm");
  const guestNameInput = $("guestNameInput");
  const guestNameError = $("guestNameError");
  const guestSubmitBtn = $("guestSubmitBtn");
  const backFromGuestBtn = $("backFromGuestBtn");

  const desktopSetupCard = $("desktopSetupCard");
  const toggleDesktopSetupBtn = $("toggleDesktopSetupBtn");
  const desktopRemoteForm = $("desktopRemoteForm");
  const desktopRemoteUrl = $("desktopRemoteUrl");
  const desktopRemoteError = $("desktopRemoteError");
  const desktopOAuthForm = $("desktopOAuthForm");
  const desktopGoogleClientId = $("desktopGoogleClientId");
  const desktopGoogleClientSecret = $("desktopGoogleClientSecret");
  const desktopCallbackHint = $("desktopCallbackHint");
  const desktopSetupError = $("desktopSetupError");
  const desktopSaveOAuthBtn = $("desktopSaveOAuthBtn");
  let googleConfigured = null;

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

  function saveUserAndFinish(user, migrated = false) {
    if (user) {
      localStorage.setItem(STORAGE_AUTH_USER, JSON.stringify(user));
      if (user.is_guest && user.id) {
        localStorage.setItem(STORAGE_LAST_GUEST_ID, user.id);
      }
    }
    window.location.replace(migrated ? "/?migrated=1" : "/");
  }

  function showStep(step) {
    authStep1.hidden = step !== 1;
    usernameSetupForm.hidden = step !== 2;
    if (guestNameForm) guestNameForm.hidden = step !== 3;
    authError.hidden = true;
    usernameError.hidden = true;
    if (guestNameError) guestNameError.hidden = true;
    if (step === 2) {
      usernameInput.value = "";
      usernameInput.focus();
    } else if (step === 3 && guestNameInput) {
      guestNameInput.value = "";
      guestNameInput.focus();
    }
  }

  async function maybeRevealDesktopSetup(expandCard = false) {
    if (!window.giniDesktop || !desktopSetupCard) return;
    if (toggleDesktopSetupBtn) toggleDesktopSetupBtn.hidden = false;
    if (desktopCallbackHint) {
      desktopCallbackHint.textContent = `Authorized redirect URI: ${window.location.origin}/api/auth/google/callback`;
    }
    try {
      const cfg = await window.giniDesktop.getBackendConfig();
      if (cfg?.remoteUrl && desktopRemoteUrl) {
        desktopRemoteUrl.value = cfg.remoteUrl;
      }
    } catch {
      // ignore
    }
    if (expandCard) {
      desktopSetupCard.hidden = false;
    }
  }

  async function refreshProviderStatus() {
    try {
      const res = await fetch(apiUrl("/auth/providers"), { credentials: "same-origin" });
      if (res.ok) {
        const prov = await res.json();
        googleConfigured = Boolean(prov?.google);
      }
    } catch {
      googleConfigured = null;
    }
  }

  async function checkExistingSession() {
    const params = new URLSearchParams(window.location.search);
    const urlError = params.get("auth_error");
    if (urlError) {
      history.replaceState({}, "", window.location.pathname);
      authError.textContent = urlError;
      authError.hidden = false;
      await maybeRevealDesktopSetup(/not configured/i.test(urlError));
      await refreshProviderStatus();
      return;
    }
    if (params.get("step") === "username") {
      showStep(2);
      return;
    }
    await maybeRevealDesktopSetup(false);
    await refreshProviderStatus();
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
          return;
        }
        if (user && user.is_guest && guestNoticeBanner) {
          guestNoticeBanner.textContent =
            `Signed in as Guest (${user.name}). Sign in with Google below to transfer all your guest chats and memories.`;
          guestNoticeBanner.hidden = false;
        }
      }
    } catch {
      // stay on auth page
    }
  }

  async function submitGuestName(e) {
    e.preventDefault();
    if (!guestNameError || !guestNameInput || !guestSubmitBtn) return;
    guestNameError.hidden = true;
    const name = guestNameInput.value.trim();
    if (name.length < 2) {
      guestNameError.textContent = "Please enter your name (at least 2 characters).";
      guestNameError.hidden = false;
      return;
    }
    guestSubmitBtn.disabled = true;
    try {
      const res = await fetch(apiUrl("/auth/guest"), {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || !data.user) {
        guestNameError.textContent = data.detail || "Could not start Guest session.";
        guestNameError.hidden = false;
        return;
      }
      saveUserAndFinish(data.user);
    } catch {
      guestNameError.textContent = "Server unreachable right now. Please try again.";
      guestNameError.hidden = false;
    } finally {
      guestSubmitBtn.disabled = false;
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
    googleAuthBtn?.addEventListener("click", async () => {
      if (googleConfigured === false) {
        if (window.giniDesktop) {
          await maybeRevealDesktopSetup(true);
          authError.textContent =
            "Google Sign-In is not configured on this app yet. Add Google OAuth keys or connect to a hosted GINI server below" +
            (pageMode === "login" ? ", or click Continue as Guest." : ".");
        } else {
          authError.textContent =
            pageMode === "login"
              ? "Google Sign-In is not configured on this server yet. Click Continue as Guest below."
              : "Google Sign-In is not configured on this server yet.";
        }
        authError.hidden = false;
        return;
      }
      const clientParam = window.GiniAndroid ? "&client=android" : "";
      const target = new URL(apiUrl(`/auth/google/start?mode=${pageMode}${clientParam}`), window.location.href).href;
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

    toggleDesktopSetupBtn?.addEventListener("click", () => {
      if (!desktopSetupCard) return;
      desktopSetupCard.hidden = !desktopSetupCard.hidden;
    });

    tryGuestBtn?.addEventListener("click", () => showStep(3));
    backFromGuestBtn?.addEventListener("click", () => showStep(1));
    guestNameForm?.addEventListener("submit", submitGuestName);

    desktopRemoteForm?.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!window.giniDesktop) return;
      if (desktopRemoteError) desktopRemoteError.hidden = true;
      const remoteUrl = (desktopRemoteUrl?.value || "").trim();
      if (!/^https?:\/\//i.test(remoteUrl)) {
        if (desktopRemoteError) {
          desktopRemoteError.textContent = "Enter a valid http:// or https:// GINI server URL.";
          desktopRemoteError.hidden = false;
        }
        return;
      }
      try {
        await window.giniDesktop.setBackendConfig({ mode: "remote", remoteUrl });
      } catch (err) {
        if (desktopRemoteError) {
          desktopRemoteError.textContent = err?.message || "Could not connect to server.";
          desktopRemoteError.hidden = false;
        }
      }
    });

    desktopOAuthForm?.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!window.giniDesktop) return;
      desktopSetupError.hidden = true;
      const clientId = (desktopGoogleClientId?.value || "").trim();
      const clientSecret = (desktopGoogleClientSecret?.value || "").trim();
      if (!clientId || !clientSecret) {
        desktopSetupError.textContent = "Enter both Google Client ID and Client Secret.";
        desktopSetupError.hidden = false;
        return;
      }
      desktopSaveOAuthBtn.disabled = true;
      try {
        await window.giniDesktop.saveLocalOAuthConfig({ clientId, clientSecret });
      } catch (err) {
        desktopSetupError.textContent = err?.message || "Could not save Google OAuth settings.";
        desktopSetupError.hidden = false;
        desktopSaveOAuthBtn.disabled = false;
      }
    });

    usernameSetupForm?.addEventListener("submit", submitUsernameSetup);
  }

  loadTheme();
  bindEvents();
  checkExistingSession();
})();
