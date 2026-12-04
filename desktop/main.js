"use strict";

const { app, BrowserWindow, ipcMain, shell } = require("electron");
const { spawn } = require("child_process");
const fs = require("fs");
const http = require("http");
const net = require("net");
const path = require("path");
const { autoUpdater } = require("electron-updater");

const SINGLE_INSTANCE = app.requestSingleInstanceLock();
if (!SINGLE_INSTANCE) {
  app.quit();
}

let mainWindow = null;
let serverProc = null;
let frontendProc = null;
let activeFrontendUrl = "";

const updaterState = {
  platform: "windows",
  status: "idle",
  currentVersion: app.getVersion(),
  latestVersion: app.getVersion(),
  updateAvailable: false,
  releaseNotes: "",
  progress: 0,
  transferredBytes: 0,
  totalBytes: 0,
  bytesPerSecond: 0,
  error: "",
};

function resourceRoot() {
  if (app.isPackaged) {
    return path.join(process.resourcesPath, "app");
  }
  return path.resolve(__dirname, "..");
}

function readVersionJson() {
  const candidates = [
    path.join(resourceRoot(), "version.json"),
    path.resolve(__dirname, "..", "version.json"),
  ];
  for (const file of candidates) {
    try {
      if (fs.existsSync(file)) {
        return JSON.parse(fs.readFileSync(file, "utf-8"));
      }
    } catch {
      // fallback below
    }
  }
  return {
    name: "GINI",
    version: app.getVersion() || "1.0.0",
    versionCode: 10000,
    githubRepo: "Vidya-Inc/GINI",
  };
}

function desktopConfigPath() {
  return path.join(app.getPath("userData"), "desktop-config.json");
}

function loadDesktopConfig() {
  const defaults = { mode: "local", remoteUrl: "" };
  try {
    const file = desktopConfigPath();
    if (fs.existsSync(file)) {
      const parsed = JSON.parse(fs.readFileSync(file, "utf-8"));
      return {
        mode: parsed.mode === "remote" ? "remote" : "local",
        remoteUrl: typeof parsed.remoteUrl === "string" ? parsed.remoteUrl.trim() : "",
      };
    }
  } catch {
    // ignore malformed config
  }
  return defaults;
}

function saveDesktopConfig(nextCfg) {
  const safe = {
    mode: nextCfg?.mode === "remote" ? "remote" : "local",
    remoteUrl: typeof nextCfg?.remoteUrl === "string" ? nextCfg.remoteUrl.trim() : "",
  };
  if (safe.mode === "remote" && safe.remoteUrl && !/^https?:\/\//i.test(safe.remoteUrl)) {
    throw new Error("Remote GINI server URL must use http:// or https://");
  }
  fs.mkdirSync(app.getPath("userData"), { recursive: true });
  fs.writeFileSync(desktopConfigPath(), JSON.stringify(safe, null, 2), "utf-8");
  return safe;
}

function findPythonExe() {
  const localPy = path.join(process.env.LOCALAPPDATA || "", "Python", "bin", "python.exe");
  if (localPy && fs.existsSync(localPy)) return localPy;
  return "python";
}

function pickFreePort(preferred) {
  return new Promise((resolve) => {
    const tryPort = (candidate) => {
      const srv = net.createServer();
      srv.once("error", () => tryPort(candidate + 1));
      srv.once("listening", () => {
        const chosen = srv.address().port;
        srv.close(() => resolve(chosen));
      });
      srv.listen(candidate, "127.0.0.1");
    };
    tryPort(preferred);
  });
}

function waitForHttp(url, timeoutMs = 15000) {
  const started = Date.now();
  return new Promise((resolve, reject) => {
    const poll = () => {
      if (Date.now() - started > timeoutMs) {
        reject(new Error(`Timed out waiting for ${url}`));
        return;
      }
      const req = http.get(url, (res) => {
        res.resume();
        if (res.statusCode && res.statusCode < 500) {
          resolve();
        } else {
          setTimeout(poll, 250);
        }
      });
      req.on("error", () => setTimeout(poll, 250));
      req.setTimeout(1500, () => {
        req.destroy();
        setTimeout(poll, 250);
      });
    };
    poll();
  });
}

function stopLocalServers() {
  for (const proc of [frontendProc, serverProc]) {
    if (proc && !proc.killed) {
      try {
        proc.kill();
      } catch {
        // ignore
      }
    }
  }
  frontendProc = null;
  serverProc = null;
}

function probeLocalGini(url, timeoutMs = 1200) {
  return new Promise((resolve) => {
    const req = http.get(url, (res) => {
      res.resume();
      resolve(res.statusCode === 200);
    });
    req.on("error", () => resolve(false));
    req.setTimeout(timeoutMs, () => {
      req.destroy();
      resolve(false);
    });
  });
}

async function startLocalBackendAndFrontend() {
  // Reuse an already-running local GINI instance at :3000 if healthy (e.g. started via start_gini.bat)
  if (await probeLocalGini("http://127.0.0.1:3000/api/version")) {
    return "http://127.0.0.1:3000";
  }

  const root = resourceRoot();
  const serverScript = path.join(root, "server", "app.py");
  const frontendScript = path.join(root, "frontend", "serve.py");

  if (!fs.existsSync(serverScript) || !fs.existsSync(frontendScript)) {
    throw new Error("Local GINI server files not found in application bundle.");
  }

  const backendPort = await pickFreePort(8000);
  const frontendPort = await pickFreePort(3000);
  const userDataDir = path.join(app.getPath("userData"), "data");
  const docsDir = path.join(userDataDir, "documents");
  fs.mkdirSync(docsDir, { recursive: true });

  const py = findPythonExe();
  let defaultOAuth = {};
  try {
    const defPath = path.join(__dirname, "assets", "oauth-defaults.json");
    if (fs.existsSync(defPath)) {
      defaultOAuth = JSON.parse(fs.readFileSync(defPath, "utf-8").replace(/^\uFEFF/, "")) || {};
    }
  } catch {
    defaultOAuth = {};
  }

  const env = {
    ...(defaultOAuth.clientId && defaultOAuth.clientSecret
      ? {
          GINI_GOOGLE_CLIENT_ID: String(defaultOAuth.clientId),
          GINI_GOOGLE_CLIENT_SECRET: String(defaultOAuth.clientSecret),
        }
      : {}),
    ...process.env,
    GINI_HOST: "127.0.0.1",
    GINI_PORT: String(backendPort),
    GINI_FRONTEND_HOST: "127.0.0.1",
    GINI_FRONTEND_PORT: String(frontendPort),
    GINI_LLM_URL: `http://127.0.0.1:${backendPort}`,
    GINI_DATA_DIR: userDataDir,
    GINI_DOCS_DIR: docsDir,
    GINI_DB_PATH: path.join(userDataDir, "gini.db"),
    GINI_CORS_ORIGINS: `http://127.0.0.1:${frontendPort},http://localhost:${frontendPort}`,
  };

  serverProc = spawn(py, [serverScript], { cwd: path.join(root, "server"), env, stdio: "ignore" });
  frontendProc = spawn(py, [frontendScript], { cwd: path.join(root, "frontend"), env, stdio: "ignore" });

  const targetUrl = `http://127.0.0.1:${frontendPort}`;
  await waitForHttp(`${targetUrl}/api/health`, 15000);
  return targetUrl;
}

function saveUserDataOAuthEnv(clientId, clientSecret) {
  const cleanId = String(clientId || "").trim();
  const cleanSec = String(clientSecret || "").trim();
  if (!cleanId || !cleanSec) {
    throw new Error("Both Google Client ID and Client Secret are required.");
  }
  const userDataDir = path.join(app.getPath("userData"), "data");
  fs.mkdirSync(userDataDir, { recursive: true });
  const envFile = path.join(userDataDir, ".env");
  const kept = [];
  if (fs.existsSync(envFile)) {
    for (const line of fs.readFileSync(envFile, "utf-8").split(/\r?\n/)) {
      if (line.startsWith("GINI_GOOGLE_CLIENT_ID=") || line.startsWith("GINI_GOOGLE_CLIENT_SECRET=")) {
        continue;
      }
      if (line.trim()) kept.push(line);
    }
  }
  kept.push(`GINI_GOOGLE_CLIENT_ID=${cleanId}`);
  kept.push(`GINI_GOOGLE_CLIENT_SECRET=${cleanSec}`);
  fs.writeFileSync(envFile, kept.join("\n") + "\n", "utf-8");
  return envFile;
}

function broadcastUpdaterState(patch) {
  Object.assign(updaterState, patch);
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send("updater:state", { ...updaterState });
  }
}

function configureAutoUpdater() {
  const vInfo = readVersionJson();
  const [owner, repo] = String(vInfo.githubRepo || "Vidya-Inc/GINI").split("/", 2);
  autoUpdater.autoDownload = false;
  autoUpdater.autoInstallOnAppQuit = false;
  autoUpdater.allowPrerelease = false;
  autoUpdater.setFeedURL({
    provider: "github",
    owner: owner || "Vidya-Inc",
    repo: repo || "GINI",
    releaseType: "release",
  });

  autoUpdater.on("checking-for-update", () => {
    broadcastUpdaterState({ status: "checking", error: "" });
  });

  autoUpdater.on("update-available", (info) => {
    const notes = Array.isArray(info.releaseNotes)
      ? info.releaseNotes.map((n) => (typeof n === "string" ? n : n.note || "")).join("\n")
      : String(info.releaseNotes || "");
    broadcastUpdaterState({
      status: "update_available",
      latestVersion: info.version || updaterState.currentVersion,
      updateAvailable: true,
      releaseNotes: notes,
      progress: 0,
      error: "",
    });
  });

  autoUpdater.on("update-not-available", (info) => {
    broadcastUpdaterState({
      status: "up_to_date",
      latestVersion: info?.version || updaterState.currentVersion,
      updateAvailable: false,
      progress: 0,
      error: "",
    });
  });

  autoUpdater.on("download-progress", (p) => {
    broadcastUpdaterState({
      status: "downloading",
      progress: Math.round(p.percent || 0),
      transferredBytes: p.transferred || 0,
      totalBytes: p.total || 0,
      bytesPerSecond: p.bytesPerSecond || 0,
      error: "",
    });
  });

  autoUpdater.on("update-downloaded", (info) => {
    broadcastUpdaterState({
      status: "ready_to_install",
      latestVersion: info?.version || updaterState.latestVersion,
      progress: 100,
      error: "",
    });
  });

  autoUpdater.on("error", (err) => {
    const msg = String(err?.message || err || "Update error");
    const offline = /ENOTFOUND|EAI_AGAIN|ECONNRESET|ETIMEDOUT|net::ERR_INTERNET_DISCONNECTED/i.test(msg);
    broadcastUpdaterState({
      status: offline ? "offline" : "error",
      error: offline
        ? "No internet connection. Connect to the internet to check for updates."
        : msg,
    });
  });
}

async function createWindow() {
  const iconPath = path.join(__dirname, "assets", "icon.png");
  mainWindow = new BrowserWindow({
    width: 1220,
    height: 820,
    minWidth: 780,
    minHeight: 580,
    title: "GINI",
    icon: fs.existsSync(iconPath) ? iconPath : undefined,
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });

  // Strip Electron token from UA so Google OAuth does not block embedded window navigation
  const cleanUa = mainWindow.webContents.getUserAgent().replace(/\s*Electron\/[^\s]+/gi, "");
  mainWindow.webContents.setUserAgent(cleanUa);

  // Open external links & GitHub releases safely in default browser; allow Google OAuth + configured server inside window
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//i.test(url)) {
      shell.openExternal(url);
    }
    return { action: "deny" };
  });

  const cfg = loadDesktopConfig();
  if (cfg.mode === "remote" && cfg.remoteUrl) {
    activeFrontendUrl = cfg.remoteUrl;
    await mainWindow.loadURL(activeFrontendUrl);
    return;
  }

  try {
    activeFrontendUrl = await startLocalBackendAndFrontend();
    await mainWindow.loadURL(activeFrontendUrl);
  } catch (err) {
    const html = `
      <html><body style="font-family:Segoe UI,sans-serif;padding:40px;background:#ffffff;color:#0a0a0a;">
        <h2>GINI could not start local Python services</h2>
        <p>${String(err.message || err).replace(/[<>&]/g, "")}</p>
        <p>Ensure Python 3.10+ and Ollama are installed, or configure a remote GINI server URL.</p>
      </body></html>
    `;
    await mainWindow.loadURL(`data:text/html;charset=utf-8,${encodeURIComponent(html)}`);
  }
}

ipcMain.handle("app:isPackaged", () => app.isPackaged);
ipcMain.handle("app:getVersionInfo", () => {
  const info = readVersionJson();
  return {
    ...info,
    currentVersion: app.isPackaged ? app.getVersion() : info.version,
    updaterState: { ...updaterState },
  };
});

ipcMain.handle("updater:check", async () => {
  if (!app.isPackaged) {
    broadcastUpdaterState({ status: "checking", error: "" });
    const vInfo = readVersionJson();
    try {
      const apiBase = activeFrontendUrl || "http://127.0.0.1:3000";
      const res = await fetch(`${apiBase}/api/update/check?platform=windows&current_version=${encodeURIComponent(vInfo.version)}&force=true`);
      const data = await res.json();
      broadcastUpdaterState({
        status: data.status,
        latestVersion: data.latestVersion || vInfo.version,
        updateAvailable: Boolean(data.updateAvailable),
        releaseNotes: data.releaseNotes || "",
        error: data.error || "",
      });
    } catch (err) {
      broadcastUpdaterState({ status: "offline", error: "Update service unavailable." });
    }
    return { ...updaterState };
  }
  await autoUpdater.checkForUpdates();
  return { ...updaterState };
});

ipcMain.handle("updater:download", async () => {
  if (!app.isPackaged) {
    broadcastUpdaterState({
      status: "error",
      error: "In-app binary download runs in installed Windows setup builds. Use the GitHub Release link.",
    });
    return { ...updaterState };
  }
  broadcastUpdaterState({ status: "downloading", progress: 0, error: "" });
  await autoUpdater.downloadUpdate();
  return { ...updaterState };
});

ipcMain.handle("updater:install", async () => {
  if (!app.isPackaged || updaterState.status !== "ready_to_install") {
    return false;
  }
  stopLocalServers();
  setImmediate(() => {
    autoUpdater.quitAndInstall(false, true);
  });
  return true;
});

ipcMain.handle("backend:getConfig", () => loadDesktopConfig());
ipcMain.handle("backend:setConfig", async (_e, cfg) => {
  const saved = saveDesktopConfig(cfg);
  if (saved.mode === "remote" && saved.remoteUrl) {
    stopLocalServers();
    activeFrontendUrl = saved.remoteUrl;
    if (mainWindow && !mainWindow.isDestroyed()) {
      await mainWindow.loadURL(activeFrontendUrl);
    }
  } else {
    stopLocalServers();
    activeFrontendUrl = await startLocalBackendAndFrontend();
    if (mainWindow && !mainWindow.isDestroyed()) {
      await mainWindow.loadURL(activeFrontendUrl);
    }
  }
  return saved;
});

ipcMain.handle("backend:saveOAuthConfig", async (_e, cfg) => {
  saveUserDataOAuthEnv(cfg?.clientId, cfg?.clientSecret);
  saveDesktopConfig({ mode: "local", remoteUrl: "" });
  stopLocalServers();
  activeFrontendUrl = await startLocalBackendAndFrontend();
  if (mainWindow && !mainWindow.isDestroyed()) {
    await mainWindow.loadURL(`${activeFrontendUrl}/login`);
  }
  return { ok: true, url: activeFrontendUrl };
});

ipcMain.handle("app:openExternal", (_e, url) => {
  if (typeof url === "string" && /^https:\/\//i.test(url)) {
    return shell.openExternal(url);
  }
  return false;
});

app.on("second-instance", () => {
  if (mainWindow) {
    if (mainWindow.isMinimized()) mainWindow.restore();
    mainWindow.focus();
  }
});

app.whenReady().then(async () => {
  const vInfo = readVersionJson();
  updaterState.currentVersion = app.isPackaged ? app.getVersion() : vInfo.version;
  updaterState.latestVersion = updaterState.currentVersion;
  configureAutoUpdater();
  await createWindow();
});

app.on("before-quit", () => {
  stopLocalServers();
});

app.on("window-all-closed", () => {
  stopLocalServers();
  if (process.platform !== "darwin") {
    app.quit();
  }
});
