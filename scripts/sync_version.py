"""Centralized version validator & synchronizer for GINI (Python stdlib only)."""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))

from versioning import compute_version_code, parse_semver

VERSION_JSON = ROOT / "version.json"
DESKTOP_PKG = ROOT / "desktop" / "package.json"


def load_root_version() -> dict:
    return json.loads(VERSION_JSON.read_text(encoding="utf-8"))


def sync_all(new_version: str | None = None) -> dict:
    data = load_root_version()
    ver = (new_version or data["version"]).lstrip("v").strip()
    parsed = parse_semver(ver)
    if not parsed or parsed[3]:
        raise SystemExit(f"Invalid stable semantic version: {ver!r} (expected MAJOR.MINOR.PATCH)")

    code = compute_version_code(ver)
    data["version"] = ver
    data["versionCode"] = code
    VERSION_JSON.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    if DESKTOP_PKG.is_file():
        pkg = json.loads(DESKTOP_PKG.read_text(encoding="utf-8"))
        pkg["version"] = ver
        owner, repo = data["githubRepo"].split("/", 1)
        if "build" in pkg and isinstance(pkg["build"], dict):
            pkg["build"]["appId"] = data["windowsAppId"]
            pkg["build"]["publish"] = {
                "provider": "github",
                "owner": owner,
                "repo": repo,
                "releaseType": "release",
            }
        DESKTOP_PKG.write_text(json.dumps(pkg, indent=2) + "\n", encoding="utf-8")

    return data


def check_consistency(expected_tag: str | None = None) -> None:
    data = load_root_version()
    ver = data["version"]
    parsed = parse_semver(ver)
    if not parsed or parsed[3]:
        raise SystemExit(f"version.json must hold a stable MAJOR.MINOR.PATCH version, got {ver!r}")

    expected_code = compute_version_code(ver)
    if int(data.get("versionCode", -1)) != expected_code:
        raise SystemExit(
            f"versionCode mismatch in version.json: expected {expected_code}, got {data.get('versionCode')}"
        )

    if expected_tag:
        clean_tag = expected_tag.strip()
        if clean_tag != f"v{ver}":
            raise SystemExit(
                f"Git tag {clean_tag!r} does not match version.json version 'v{ver}'"
            )

    if DESKTOP_PKG.is_file():
        pkg = json.loads(DESKTOP_PKG.read_text(encoding="utf-8"))
        if pkg.get("version") != ver:
            raise SystemExit(
                f"desktop/package.json version {pkg.get('version')!r} != version.json {ver!r}"
            )

    print(f"VERSION_SYNC_OK v{ver} (versionCode={expected_code}, repo={data['githubRepo']})")


def main() -> int:
    parser = argparse.ArgumentParser(description="Manage and verify GINI version metadata.")
    parser.add_argument("--set", dest="set_ver", help="Set a new semantic version (e.g. 1.0.1)")
    parser.add_argument("--check", action="store_true", help="Verify all version references match")
    parser.add_argument("--tag", help="Verify expected git release tag matches version.json (e.g. v1.0.0)")
    args = parser.parse_args()

    if args.set_ver:
        updated = sync_all(args.set_ver)
        print(f"Updated GINI version to {updated['version']} (versionCode={updated['versionCode']})")
    elif args.check:
        check_consistency(args.tag)
    else:
        data = sync_all()
        print(f"Synced GINI version {data['version']} (versionCode={data['versionCode']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
