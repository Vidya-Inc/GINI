"""Centralized Semantic Versioning & public GitHub Releases updater (Python stdlib only)."""
import hashlib
import hmac
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Dict, Optional, Tuple

ROOT_DIR = Path(__file__).resolve().parent.parent
VERSION_FILE = ROOT_DIR / "version.json"

_SEMVER_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$")
_SHA_LINE_RE = re.compile(r"^([a-fA-F0-9]{64})\s+\*?(.+)$")
_GITHUB_API_TIMEOUT_S = 10.0
_CACHE_TTL_S = 300.0
_MAX_SUMS_BYTES = 64 * 1024

_CACHE_LOCK = threading.Lock()
_RELEASE_CACHE: Dict[str, dict] = {}


def parse_semver(raw: str) -> Optional[Tuple[int, int, int, bool]]:
    """Return (major, minor, patch, is_prerelease) or None if invalid."""
    m = _SEMVER_RE.match((raw or "").strip())
    if not m:
        return None
    major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3))
    is_pre = "-" in (raw or "").strip().lstrip("v")
    return major, minor, patch, is_pre


def compare_semver(current: str, latest: str) -> int:
    """Return 1 if latest > current, -1 if latest < current, 0 if equal."""
    c = parse_semver(current)
    l = parse_semver(latest)
    if not c or not l:
        return 0
    ct = c[:3]
    lt = l[:3]
    if lt > ct:
        return 1
    if lt < ct:
        return -1
    return 0


def compute_version_code(version: str) -> int:
    parsed = parse_semver(version)
    if not parsed:
        raise ValueError(f"Invalid semantic version: {version!r}")
    major, minor, patch, _ = parsed
    return major * 10000 + minor * 100 + patch


def get_version_info() -> dict:
    fallback = {
        "name": "GINI",
        "version": "1.0.0",
        "versionCode": 10000,
        "githubRepo": "Vidya-Inc/GINI",
        "androidApplicationId": "com.vidya.gini",
        "windowsAppId": "com.vidya.gini.desktop",
    }
    if VERSION_FILE.is_file():
        try:
            raw = json.loads(VERSION_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                fallback.update(raw)
        except Exception:
            pass
    env_repo = os.environ.get("GINI_GITHUB_REPO", "").strip()
    if env_repo:
        fallback["githubRepo"] = env_repo
    return fallback


def parse_checksums_text(raw: str) -> Dict[str, str]:
    sums: Dict[str, str] = {}
    for line in (raw or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = _SHA_LINE_RE.match(line)
        if m:
            digest = m.group(1).lower()
            fname = m.group(2).strip().rsplit("/", 1)[-1]
            sums[fname] = digest
    return sums


def verify_sha256_bytes(data: bytes, expected_hex: str) -> bool:
    clean = (expected_hex or "").strip().lower()
    if not re.fullmatch(r"[a-f0-9]{64}", clean):
        return False
    actual = hashlib.sha256(data).hexdigest().lower()
    return hmac.compare_digest(actual, clean)


def _default_http_get(url: str, headers: Dict[str, str]) -> Tuple[int, Dict[str, str], bytes]:
    if not url.startswith("https://"):
        raise ValueError("Refusing non-HTTPS update URL.")
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=_GITHUB_API_TIMEOUT_S) as resp:
        hdrs = {k.lower(): v for k, v in resp.headers.items()}
        return resp.status, hdrs, resp.read(256 * 1024)


def _pick_release_assets(assets_list: list, checksums: Dict[str, str]) -> dict:
    android_asset = None
    windows_asset = None
    checksum_asset = None
    manifest_asset = None

    for item in assets_list or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        url = str(item.get("browser_download_url") or "")
        size = int(item.get("size") or 0)
        if not url.startswith("https://"):
            continue
        low = name.lower()
        entry = {
            "name": name,
            "url": url,
            "size": size,
            "sha256": checksums.get(name, ""),
        }
        if low.endswith(".apk") and (not android_asset or "android" in low):
            android_asset = entry
        elif low.endswith(".exe") and ("setup" in low or "windows" in low or not windows_asset):
            windows_asset = entry
        elif low in ("sha256sums.txt", "checksums.txt"):
            checksum_asset = entry
        elif low == "release-manifest.json":
            manifest_asset = entry

    return {
        "android": android_asset,
        "windows": windows_asset,
        "checksums": checksum_asset,
        "manifest": manifest_asset,
    }


def clear_release_cache() -> None:
    with _CACHE_LOCK:
        _RELEASE_CACHE.clear()


def check_github_release(
    platform: str = "all",
    current_version: Optional[str] = None,
    github_repo: Optional[str] = None,
    fetcher: Optional[Callable[[str, Dict[str, str]], Tuple[int, Dict[str, str], bytes]]] = None,
    force: bool = False,
) -> dict:
    """Query public GitHub Releases API for the latest stable GINI release."""
    info = get_version_info()
    cur_ver = (current_version or info.get("version") or "1.0.0").lstrip("v").strip()
    repo = (github_repo or info.get("githubRepo") or "").strip().strip("/")
    fetch = fetcher or _default_http_get

    base_res = {
        "platform": platform,
        "githubRepo": repo,
        "currentVersion": cur_ver,
        "latestVersion": cur_ver,
        "updateAvailable": False,
        "status": "error",
        "releaseName": "",
        "releaseNotes": "",
        "publishedAt": "",
        "htmlUrl": f"https://github.com/{repo}/releases" if repo else "",
        "assets": {"android": None, "windows": None, "checksums": None, "manifest": None},
        "error": "",
    }

    if not repo or "/" not in repo:
        base_res["error"] = "GitHub repository is not configured in version.json."
        return base_res

    now = time.time()
    cached_etag = ""
    with _CACHE_LOCK:
        cached = _RELEASE_CACHE.get(repo)
        if cached and not force and (now - cached["ts"]) < _CACHE_TTL_S:
            data = dict(cached["payload"])
            data["platform"] = platform
            data["currentVersion"] = cur_ver
            data["updateAvailable"] = compare_semver(cur_ver, data.get("latestVersion", cur_ver)) > 0
            data["status"] = "update_available" if data["updateAvailable"] else "up_to_date"
            return data
        if cached:
            cached_etag = cached.get("etag", "")

    api_url = f"https://api.github.com/repos/{repo}/releases/latest"
    req_headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"GINI-Updater/{cur_ver}",
    }
    if cached_etag and not force:
        req_headers["If-None-Match"] = cached_etag

    try:
        status_code, resp_headers, raw_body = fetch(api_url, req_headers)
    except urllib.error.HTTPError as exc:
        if exc.code == 304 and repo in _RELEASE_CACHE:
            with _CACHE_LOCK:
                _RELEASE_CACHE[repo]["ts"] = now
                data = dict(_RELEASE_CACHE[repo]["payload"])
            data["platform"] = platform
            data["currentVersion"] = cur_ver
            data["updateAvailable"] = compare_semver(cur_ver, data.get("latestVersion", cur_ver)) > 0
            data["status"] = "update_available" if data["updateAvailable"] else "up_to_date"
            return data
        if exc.code == 404:
            base_res["status"] = "no_release"
            base_res["error"] = "No published GitHub release exists yet."
            return base_res
        if exc.code in (403, 429):
            base_res["status"] = "rate_limited"
            base_res["error"] = "GitHub API rate limit reached. Please try again shortly."
            return base_res
        base_res["status"] = "error"
        base_res["error"] = f"GitHub API returned HTTP {exc.code}."
        return base_res
    except urllib.error.URLError:
        base_res["status"] = "offline"
        base_res["error"] = "No internet connection or GitHub is unreachable."
        return base_res
    except TimeoutError:
        base_res["status"] = "offline"
        base_res["error"] = "Update check timed out. Check your internet connection."
        return base_res
    except Exception as exc:
        base_res["status"] = "error"
        base_res["error"] = f"Could not check for updates: {exc}"
        return base_res

    if status_code == 304 and repo in _RELEASE_CACHE:
        with _CACHE_LOCK:
            _RELEASE_CACHE[repo]["ts"] = now
            data = dict(_RELEASE_CACHE[repo]["payload"])
        data["platform"] = platform
        data["currentVersion"] = cur_ver
        data["updateAvailable"] = compare_semver(cur_ver, data.get("latestVersion", cur_ver)) > 0
        data["status"] = "update_available" if data["updateAvailable"] else "up_to_date"
        return data

    try:
        rel = json.loads(raw_body.decode("utf-8"))
        if not isinstance(rel, dict):
            raise ValueError("Malformed JSON response")
    except Exception:
        base_res["status"] = "error"
        base_res["error"] = "Invalid release metadata received from GitHub."
        return base_res

    if rel.get("draft") or rel.get("prerelease"):
        base_res["status"] = "no_release"
        base_res["error"] = "Latest release is not a stable production build."
        return base_res

    tag = str(rel.get("tag_name") or "").strip()
    parsed = parse_semver(tag)
    if not parsed or parsed[3]:
        base_res["status"] = "no_release"
        base_res["error"] = f"Unsupported release version tag '{tag}'."
        return base_res

    latest_ver = f"{parsed[0]}.{parsed[1]}.{parsed[2]}"
    assets_raw = rel.get("assets") or []

    # Optionally fetch SHA256SUMS.txt over HTTPS when present
    checksums: Dict[str, str] = {}
    pre_assets = _pick_release_assets(assets_raw, checksums)
    sums_entry = pre_assets.get("checksums")
    if sums_entry and sums_entry.get("url"):
        try:
            _, _, sum_bytes = fetch(sums_entry["url"], {"User-Agent": f"GINI-Updater/{cur_ver}"})
            if len(sum_bytes) <= _MAX_SUMS_BYTES:
                checksums = parse_checksums_text(sum_bytes.decode("utf-8", errors="replace"))
        except Exception:
            pass

    assets = _pick_release_assets(assets_raw, checksums)
    is_newer = compare_semver(cur_ver, latest_ver) > 0

    payload = {
        "platform": platform,
        "githubRepo": repo,
        "currentVersion": cur_ver,
        "latestVersion": latest_ver,
        "updateAvailable": is_newer,
        "status": "update_available" if is_newer else "up_to_date",
        "releaseName": str(rel.get("name") or f"GINI v{latest_ver}"),
        "releaseNotes": str(rel.get("body") or "").strip(),
        "publishedAt": str(rel.get("published_at") or ""),
        "htmlUrl": str(rel.get("html_url") or base_res["htmlUrl"]),
        "assets": assets,
        "error": "",
    }

    with _CACHE_LOCK:
        _RELEASE_CACHE[repo] = {
            "ts": now,
            "etag": resp_headers.get("etag", ""),
            "payload": dict(payload),
        }

    return payload
