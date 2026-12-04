(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);

  const openSettingsBtn = $("openSettingsBtn");
  const settingsModal = $("settingsModal");
  const updatePillBtn = $("updatePillBtn");
  const updateStatusBadge = $("updateStatusBadge");
  const updateVersionMeta = $("updateVersionMeta");
  const updateMessage = $("updateMessage");
  const updateReleaseNotes = $("updateReleaseNotes");
  const updateProgressWrap = $("updateProgressWrap");
  const updateProgressBar = $("updateProgressBar");
  const updateProgressText = $("updateProgressText");
  const checkUpdatesBtn = $("checkUpdatesBtn");
  const downloadUpdateBtn = $("downloadUpdateBtn");
  const installUpdateBtn = $("installUpdateBtn");
  const releasePageLink = $("releasePageLink");

  const STATUS_LABELS = {
    idle: "Not checked yet",
    checking: "Checking for updates…",
    up_to_date: "Application is up to date",
    update_available: "Update available",
    downloading: "Downloading update…",
    verifying: "Verifying update integrity…",
    ready_to_install: "Ready to install",
    restart_required: "Restart required to finish update",
    error: "Update failed",
    rate_limited: "Update check rate-limited",
    no_release: "No published release yet",
    offline: "No internet connection",
  };

  let state = {
    platform: window.giniDesktop ? "windows" : window.GiniAndroid ? "android" : "web",
    status: "idle",
    currentVersion: "1.0.0",
    latestVersion: "1.0.0",
    updateAvailable: false,
    releaseNotes: "",
    progress: 0,
    htmlUrl: "",
    assets: null,
    error: "",
  };

  function getApiBase() {
    try {
      const saved = JSON.parse(localStorage.getItem("gini_frontend_settings_v1") || "null");
      if (saved?.apiBase) return saved.apiBase.replace(/\/+$/, "");
    } catch {
      // ignore
    }
    return window.location.protocol === "file:" ? "http://127.0.0.1:8000" : "/api";
  }

  function render() {
    if (!updateStatusBadge) return;

    const label = STATUS_LABELS[state.status] || state.status;
    updateStatusBadge.textContent = label;
    updateStatusBadge.dataset.state = state.status;

    updateVersionMeta.textContent =
      state.latestVersion && state.latestVersion !== state.currentVersion
        ? `Installed: v${state.currentVersion} · Latest: v${state.latestVersion}`
        : `Installed: v${state.currentVersion}`;

    if (state.error) {
      updateMessage.textContent = state.error;
      updateMessage.hidden = false;
    } else if (state.status === "ready_to_install") {
      updateMessage.textContent =
        state.platform === "windows"
          ? "Verified update is ready. Restart GINI when you finish your current task."
          : "Verified APK is ready. Approve installation in Android to upgrade.";
      updateMessage.hidden = false;
    } else {
      updateMessage.hidden = true;
    }

    if (state.releaseNotes) {
      updateReleaseNotes.textContent = state.releaseNotes;
      updateReleaseNotes.hidden = false;
    } else {
      updateReleaseNotes.hidden = true;
    }

    const showProgress = state.status === "downloading" || state.status === "verifying";
    updateProgressWrap.hidden = !showProgress;
    const pct = Math.max(0, Math.min(100, Number(state.progress || 0)));
    updateProgressBar.style.width = `${pct}%`;
    updateProgressText.textContent =
      state.status === "verifying" ? "Verifying SHA-256 checksum…" : `Downloading… ${pct}%`;

    checkUpdatesBtn.disabled =
      state.status === "checking" || state.status === "downloading" || state.status === "verifying";

    const canInAppDownload =
      (state.platform === "windows" || state.platform === "android") &&
      state.status === "update_available";
    downloadUpdateBtn.hidden = !canInAppDownload;
    downloadUpdateBtn.disabled = state.status === "downloading";

    const canInstall =
      (state.platform === "windows" || state.platform === "android") &&
      (state.status === "ready_to_install" || state.status === "restart_required");
    installUpdateBtn.hidden = !canInstall;
    installUpdateBtn.textContent =
      state.platform === "windows" ? "Restart & install" : "Install verified APK";

    if (state.htmlUrl) {
      releasePageLink.href = state.htmlUrl;
      releasePageLink.hidden = false;
      releasePageLink.textContent =
        state.platform === "web" && state.updateAvailable
          ? `Download v${state.latestVersion} on GitHub`
          : "View release on GitHub";
    } else {
      releasePageLink.hidden = true;
    }

    if (updatePillBtn) {
      updatePillBtn.hidden = !(state.updateAvailable || state.status === "ready_to_install");
      updatePillBtn.textContent =
        state.status === "ready_to_install"
          ? "Restart to update"
          : `Update v${state.latestVersion}`;
    }
  }

  function applyPatch(patch) {
    state = { ...state, ...patch };
    render();
  }

  async function initVersionMetadata() {
    if (window.giniDesktop) {
      try {
        const info = await window.giniDesktop.getVersionInfo();
        applyPatch({
          platform: "windows",
          currentVersion: info.currentVersion || info.version || "1.0.0",
          latestVersion: info.updaterState?.latestVersion || info.version || "1.0.0",
          status: info.updaterState?.status || "idle",
          ...(info.updaterState || {}),
        });
        window.giniDesktop.onUpdaterState((next) => applyPatch(next));
        return;
      } catch {
        // fall through to API check
      }
    }

    if (window.GiniAndroid) {
      try {
        const info = JSON.parse(window.GiniAndroid.getVersionInfo() || "{}");
        applyPatch({
          platform: "android",
          currentVersion: info.version || "1.0.0",
          latestVersion: info.version || "1.0.0",
        });
        window.addEventListener("gini-android-updater", (ev) => {
          if (ev?.detail) applyPatch(ev.detail);
        });
        return;
      } catch {
        // fall through to API check
      }
    }

    try {
      const res = await fetch(`${getApiBase()}/version`, { credentials: "same-origin" });
      if (res.ok) {
        const data = await res.json();
        applyPatch({
          currentVersion: data.version || "1.0.0",
          latestVersion: data.version || "1.0.0",
          htmlUrl: data.githubRepo ? `https://github.com/${data.githubRepo}/releases` : "",
        });
      }
    } catch {
      // ignore offline on boot
    }
  }

  async function checkUpdates(force = true) {
    applyPatch({ status: "checking", error: "" });

    if (window.giniDesktop) {
      try {
        const res = await window.giniDesktop.checkForUpdates();
        if (res) applyPatch(res);
      } catch (err) {
        applyPatch({ status: "error", error: err?.message || "Desktop update check failed." });
      }
      return;
    }

    if (window.GiniAndroid) {
      window.GiniAndroid.checkForUpdates();
      return;
    }

    try {
      const url = `${getApiBase()}/update/check?platform=${encodeURIComponent(state.platform)}&current_version=${encodeURIComponent(state.currentVersion)}&force=${force ? "true" : "false"}`;
      const res = await fetch(url, { credentials: "same-origin" });
      if (!res.ok) {
        applyPatch({ status: "error", error: `Update endpoint returned HTTP ${res.status}.` });
        return;
      }
      const data = await res.json();
      applyPatch({
        status: data.status || "error",
        currentVersion: data.currentVersion || state.currentVersion,
        latestVersion: data.latestVersion || state.currentVersion,
        updateAvailable: Boolean(data.updateAvailable),
        releaseNotes: data.releaseNotes || "",
        htmlUrl: data.htmlUrl || state.htmlUrl,
        assets: data.assets || null,
        error: data.error || "",
      });
    } catch {
      applyPatch({
        status: "offline",
        error: "No internet connection or backend unreachable.",
      });
    }
  }

  function startDownload() {
    if (window.giniDesktop) {
      window.giniDesktop.downloadUpdate().catch((err) => {
        applyPatch({ status: "error", error: err?.message || "Failed to download update." });
      });
    } else if (window.GiniAndroid) {
      window.GiniAndroid.downloadUpdate();
    }
  }

  function installUpdate() {
    if (window.giniDesktop) {
      window.giniDesktop.installUpdateAndRestart();
    } else if (window.GiniAndroid) {
      window.GiniAndroid.installUpdate();
    }
  }

  checkUpdatesBtn?.addEventListener("click", () => checkUpdates(true));
  downloadUpdateBtn?.addEventListener("click", startDownload);
  installUpdateBtn?.addEventListener("click", installUpdate);
  updatePillBtn?.addEventListener("click", () => {
    openSettingsBtn?.click();
  });
  releasePageLink?.addEventListener("click", (e) => {
    if (window.giniDesktop && state.htmlUrl) {
      e.preventDefault();
      window.giniDesktop.openExternal(state.htmlUrl);
    }
  });

  initVersionMetadata().then(() => {
    // Non-intrusive background check 3 seconds after load
    window.setTimeout(() => {
      if (state.status === "idle") {
        checkUpdates(false);
      }
    }, 3000);
  });
})();
