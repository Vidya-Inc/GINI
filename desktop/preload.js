"use strict";

const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("giniDesktop", {
  platform: "windows",
  isPackaged: () => ipcRenderer.invoke("app:isPackaged"),
  getVersionInfo: () => ipcRenderer.invoke("app:getVersionInfo"),
  checkForUpdates: () => ipcRenderer.invoke("updater:check"),
  downloadUpdate: () => ipcRenderer.invoke("updater:download"),
  installUpdateAndRestart: () => ipcRenderer.invoke("updater:install"),
  getBackendConfig: () => ipcRenderer.invoke("backend:getConfig"),
  setBackendConfig: (cfg) => ipcRenderer.invoke("backend:setConfig", cfg),
  saveLocalOAuthConfig: (cfg) => ipcRenderer.invoke("backend:saveOAuthConfig", cfg),
  openExternal: (url) => ipcRenderer.invoke("app:openExternal", url),
  onUpdaterState: (listener) => {
    if (typeof listener !== "function") return () => {};
    const handler = (_event, state) => listener(state);
    ipcRenderer.on("updater:state", handler);
    return () => ipcRenderer.removeListener("updater:state", handler);
  },
});
