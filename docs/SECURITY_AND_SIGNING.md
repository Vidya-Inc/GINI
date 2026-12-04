# Security & Signing Configuration Guide

## 1. Secrets Never Committed to Git or Packaged in Apps
The following must **never** be committed to Git or bundled into `.apk` or `.exe` installers:
- `server/.env` (`GINI_GOOGLE_CLIENT_ID`, `GINI_GOOGLE_CLIENT_SECRET`, or backend keys)
- Android signing keystores (`*.jks`, `*.keystore`) and passwords
- Windows Authenticode certificates (`*.pfx`) and passwords
- Any GitHub Personal Access Token (`GH_TOKEN`) — public GitHub Releases checks work without tokens!

## 2. Generate Your One-Time Android Production Keystore
Run once locally in an offline secure directory (outside `gini/` or inside ignored `signing/`):

```powershell
keytool -genkeypair -v -keystore gini-release.jks -alias gini-release -keyalg RSA -keysize 2048 -validity 10000
```

Keep a safe encrypted offline backup of `gini-release.jks`. Android rejects in-place APK upgrades if the signing certificate ever changes.

## 3. Convert Keystore to GitHub Actions Secret
```powershell
[Convert]::ToBase64String([IO.File]::ReadAllBytes("gini-release.jks")) | Set-Clipboard
```

Add these secrets under **Repository Settings -> Secrets and variables -> Actions**:
- `ANDROID_KEYSTORE_BASE64`: Paste base64 string
- `ANDROID_KEYSTORE_PASS`: Your keystore password
- `ANDROID_KEY_ALIAS`: `gini-release`
- `ANDROID_KEY_PASS`: Your key password

## 4. Transport & Artifact Integrity
- All GitHub API and asset downloads require `https://` URLs.
- Android validates `SHA-256` in `SHA256SUMS.txt` using constant-time digest comparison before triggering `FileProvider` install, deleting any mismatched file immediately.
- Windows `electron-updater` validates SHA-512 blockmaps from `latest.yml`, and CI publishes `SHA256SUMS.txt` alongside `GINI-Windows-Setup-v<version>.exe`.
