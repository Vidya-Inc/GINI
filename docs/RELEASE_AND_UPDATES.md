# GINI Release & Automatic Update System

## 1. Architecture Overview
- **Single Version Source (`version.json`):** Stores `version` (`"1.0.0"`), monotonic Android `versionCode` (`10000`), `githubRepo` (`"Vidya-Inc/GINI"`), `androidApplicationId` (`"com.vidya.gini"`), and `windowsAppId` (`"com.vidya.gini.desktop"`).
- **Server Update API ([server/versioning.py](file:///E:/VIDYA/vidya/repos/gini/server/versioning.py), [server/app.py](file:///E:/VIDYA/vidya/repos/gini/server/app.py)):** Exposes `GET /version` and `GET /update/check` using public HTTPS GitHub Releases endpoints (`https://api.github.com/repos/<owner>/<repo>/releases/latest`) with `ETag` caching and zero embedded tokens.
- **Windows Desktop (`desktop/`):** Electron shell + `electron-updater` (`latest.yml` + `GINI-Windows-Setup-v<version>.exe`), storing app settings and `server/data/` outside the install folder (`%APPDATA%`) so upgrades never erase chats or memory.
- **Android APK (`android/`):** Kotlin `MainActivity` + `UpdateManager` (`https://api.github.com/repos/<owner>/<repo>/releases/latest` + `SHA256SUMS.txt`), enforcing SHA-256 verification before launching `FileProvider` install intent.
- **Frontend UI ([frontend/updater.js](file:///E:/VIDYA/vidya/repos/gini/frontend/updater.js)):** Non-intrusive Settings panel + top-bar badge supporting all 10 update states without interrupting active chats.

## 2. Semantic Versioning Rules
Follow `MAJOR.MINOR.PATCH` (`version.json`):
- **MAJOR (`X.0.0`):** Breaking storage, auth, or API changes.
- **MINOR (`1.X.0`):** Backwards-compatible features.
- **PATCH (`1.0.X`):** Bug fixes and security updates.

Android `versionCode` follows `MAJOR * 10000 + MINOR * 100 + PATCH` (`1.0.0` -> `10000`, `1.0.1` -> `10001`).

Always update versions via one command:
```powershell
python scripts/sync_version.py --set 1.0.1
python scripts/sync_version.py --check
```

## 3. How to Cut a Production Release
1. Ensure all tests pass locally (`python scripts/sync_version.py --check`).
2. Bump version using `python scripts/sync_version.py --set X.Y.Z` and commit changes.
3. Create and push the annotated Git tag:
   ```powershell
   git tag -a vX.Y.Z -m "GINI vX.Y.Z"
   git push origin main --tags
   ```
4. `.github/workflows/release.yml` automatically:
   - Validates tag matches `version.json`
   - Runs Python + desktop + Android unit tests
   - Builds signed `GINI-Android-vX.Y.Z.apk` and `GINI-Windows-Setup-vX.Y.Z.exe`
   - Generates `SHA256SUMS.txt` and `release-manifest.json`
   - Publishes the GitHub Release only after all jobs pass.

## 4. Required GitHub Actions Secrets
Configure these under **GitHub Repo -> Settings -> Secrets and variables -> Actions**:
- `ANDROID_KEYSTORE_BASE64`: Base64-encoded release `.jks` keystore (`[Convert]::ToBase64String([IO.File]::ReadAllBytes("gini-release.jks"))`)
- `ANDROID_KEYSTORE_PASS`: Keystore password
- `ANDROID_KEY_ALIAS`: Signing key alias (e.g. `gini-release`)
- `ANDROID_KEY_PASS`: Key password

*(Optional for Authenticode-signed Windows EXEs: `WIN_CSC_LINK` + `WIN_CSC_KEY_PASSWORD`.)*

## 5. How Android & Windows Updates Work
- **Android:** `UpdateManager` checks `/releases/latest` -> rejects draft/prerelease -> downloads `GINI-Android-vX.Y.Z.apk` to `cacheDir/updates/` -> downloads `SHA256SUMS.txt` -> checks SHA-256 (`MessageDigest.isEqual`) -> checks `canRequestPackageInstalls()` -> prompts `FileProvider` install intent. App `SharedPreferences`, WebView cookies, and server state persist automatically because `applicationId` (`com.vidya.gini`) and keystore remain identical.
- **Windows:** `electron-updater` checks GitHub Releases `latest.yml`, verifies SHA-512 blockmaps, downloads only when the user clicks **Download**, and applies NSIS update on **Restart & install**, preserving `%APPDATA%\gini-desktop\data`.

## 6. Rotating Signing Credentials & Rollback
- **Keystore rotation (critical for Android):** Never lose or delete your release `.jks` file; back it up offline in encrypted storage. If an emergency key rotation is ever unavoidable on Android without Play App Signing, document the SHA-256 change cleanly (existing users must uninstall/reinstall once if Android signature changes).
- **Windows certificate rotation:** Update `WIN_CSC_LINK` & `WIN_CSC_KEY_PASSWORD` in GitHub Secrets and bump PATCH version.
- **Rollback a bad release:**
  1. Delete or mark the broken tag release as pre-release/draft on GitHub Releases **immediately** so `/releases/latest` falls back to the last stable release (`vX.Y.(Z-1)`).
  2. Fix forward with a new higher SemVer tag (e.g. `v1.0.2`) containing the reverted commit so users already on `v1.0.1` auto-upgrade cleanly.

## 7. Troubleshooting Failed Updates
- **Checksum mismatch:** Corrupted download or tampered proxy; deleted automatically. Retry download on stable Wi-Fi.
- **Android "Install blocked" / Permission denied:** Enable **Install unknown apps** for GINI in Android Settings (`UpdateManager` opens the screen directly).
- **Android "App not installed":** Conflicting debug vs release keystore signature; uninstall the local debug build once before switching to CI release APK.
- **Rate limit (HTTP 403/429):** GitHub unauthenticated limit is 60 req/hr per IP; GINI caches results for 5 minutes with `ETag` (`304`).

## 8. Release Checklist
- [ ] `python scripts/sync_version.py --check` prints `VERSION_SYNC_OK`
- [ ] `server/.env`, `*.jks`, and `server/data/` are untracked (`git status`)
- [ ] All unit & end-to-end tests pass
- [ ] Android release secrets are set in GitHub Actions
- [ ] Tag `vX.Y.Z` pushed -> all CI jobs green -> both APK & Windows EXE + `SHA256SUMS.txt` verified on GitHub Releases
