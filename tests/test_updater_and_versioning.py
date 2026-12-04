"""Automated test suite for GINI versioning, GitHub Releases updater, integrity & data safety."""
import hashlib
import json
import os
import re
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))

from auth_store import AuthStore
from memory_store import MemoryStore
from versioning import (
    check_github_release,
    clear_release_cache,
    compare_semver,
    compute_version_code,
    get_version_info,
    parse_checksums_text,
    verify_sha256_bytes,
)


class UpdaterAndVersioningTests(unittest.TestCase):
    def setUp(self):
        clear_release_cache()

    def test_1_fresh_version_consistency(self):
        info = get_version_info()
        self.assertRegex(info["version"], r"^\d+\.\d+\.\d+$")
        self.assertEqual(info["versionCode"], compute_version_code(info["version"]))
        self.assertEqual(compute_version_code("1.0.0"), 10000)
        self.assertEqual(compute_version_code("1.2.3"), 10203)

        desktop_pkg = json.loads((ROOT / "desktop" / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(desktop_pkg["version"], info["version"])
        self.assertEqual(desktop_pkg["build"]["appId"], info["windowsAppId"])

        gradle_text = (ROOT / "android" / "app" / "build.gradle.kts").read_text(encoding="utf-8")
        self.assertIn("../version.json", gradle_text)

        app_text = (ROOT / "server" / "app.py").read_text(encoding="utf-8")
        self.assertIn('_load_env_file(DATA_DIR / ".env")', app_text)

    def test_2_detect_newer_stable_release_and_checksums(self):
        apk_bytes = b"simulated-android-apk-v1.1.0"
        exe_bytes = b"simulated-windows-exe-v1.1.0"
        apk_sha = hashlib.sha256(apk_bytes).hexdigest()
        exe_sha = hashlib.sha256(exe_bytes).hexdigest()
        sums_text = (
            f"{apk_sha}  GINI-Android-v1.1.0.apk\n"
            f"{exe_sha}  GINI-Windows-Setup-v1.1.0.exe\n"
        ).encode("utf-8")

        release_json = json.dumps({
            "tag_name": "v1.1.0",
            "name": "GINI v1.1.0",
            "body": "- Added background update UI\n- Performance fixes",
            "published_at": "2026-12-10T10:00:00Z",
            "html_url": "https://github.com/Vidya-Inc/GINI/releases/tag/v1.1.0",
            "draft": False,
            "prerelease": False,
            "assets": [
                {
                    "name": "GINI-Android-v1.1.0.apk",
                    "browser_download_url": "https://github.com/Vidya-Inc/GINI/releases/download/v1.1.0/GINI-Android-v1.1.0.apk",
                    "size": len(apk_bytes),
                },
                {
                    "name": "GINI-Windows-Setup-v1.1.0.exe",
                    "browser_download_url": "https://github.com/Vidya-Inc/GINI/releases/download/v1.1.0/GINI-Windows-Setup-v1.1.0.exe",
                    "size": len(exe_bytes),
                },
                {
                    "name": "SHA256SUMS.txt",
                    "browser_download_url": "https://github.com/Vidya-Inc/GINI/releases/download/v1.1.0/SHA256SUMS.txt",
                    "size": len(sums_text),
                },
            ],
        }).encode("utf-8")

        def mock_fetch(url, _headers):
            if url.endswith("/releases/latest"):
                return 200, {"etag": '"v110"'}, release_json
            if url.endswith("SHA256SUMS.txt"):
                return 200, {}, sums_text
            raise AssertionError(f"Unexpected URL: {url}")

        res = check_github_release(platform="android", current_version="1.0.0", fetcher=mock_fetch, force=True)
        self.assertEqual(res["status"], "update_available")
        self.assertTrue(res["updateAvailable"])
        self.assertEqual(res["latestVersion"], "1.1.0")
        self.assertIn("Added background update UI", res["releaseNotes"])
        self.assertEqual(res["assets"]["android"]["sha256"], apk_sha)
        self.assertEqual(res["assets"]["windows"]["sha256"], exe_sha)

    def test_3_no_update_and_ignore_prerelease_or_draft(self):
        def same_ver_fetch(_url, _headers):
            payload = json.dumps({
                "tag_name": "v1.0.0",
                "name": "GINI v1.0.0",
                "draft": False,
                "prerelease": False,
                "assets": [],
            }).encode("utf-8")
            return 200, {}, payload

        res = check_github_release(current_version="1.0.0", fetcher=same_ver_fetch, force=True)
        self.assertEqual(res["status"], "up_to_date")
        self.assertFalse(res["updateAvailable"])

        def prerelease_fetch(_url, _headers):
            payload = json.dumps({
                "tag_name": "v2.0.0-beta.1",
                "draft": False,
                "prerelease": True,
                "assets": [],
            }).encode("utf-8")
            return 200, {}, payload

        res_pre = check_github_release(current_version="1.0.0", fetcher=prerelease_fetch, force=True)
        self.assertEqual(res_pre["status"], "no_release")
        self.assertFalse(res_pre["updateAvailable"])

    def test_4_network_failure_and_rate_limit_and_404(self):
        def offline_fetch(_url, _headers):
            raise urllib.error.URLError("DNS lookup failed")

        res_off = check_github_release(fetcher=offline_fetch, force=True)
        self.assertEqual(res_off["status"], "offline")
        self.assertFalse(res_off["updateAvailable"])

        def ratelimit_fetch(url, _headers):
            raise urllib.error.HTTPError(url, 403, "Forbidden", {}, None)

        res_rl = check_github_release(fetcher=ratelimit_fetch, force=True)
        self.assertEqual(res_rl["status"], "rate_limited")

        def not_found_fetch(url, _headers):
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)

        res_404 = check_github_release(fetcher=not_found_fetch, force=True)
        self.assertEqual(res_404["status"], "no_release")

    def test_5_checksum_verification_rejects_corruption(self):
        good_data = b"GINI-signed-installer-payload"
        good_sha = hashlib.sha256(good_data).hexdigest()
        self.assertTrue(verify_sha256_bytes(good_data, good_sha))
        self.assertFalse(verify_sha256_bytes(good_data + b"tamper", good_sha))
        self.assertFalse(verify_sha256_bytes(good_data, "not-a-hex-digest"))

        parsed = parse_checksums_text(f"{good_sha}  ./GINI-Windows-Setup-v1.0.0.exe\n")
        self.assertEqual(parsed["GINI-Windows-Setup-v1.0.0.exe"], good_sha)

    def test_6_semver_ordering(self):
        self.assertEqual(compare_semver("1.0.0", "1.0.1"), 1)
        self.assertEqual(compare_semver("1.0.0", "1.1.0"), 1)
        self.assertEqual(compare_semver("1.9.9", "2.0.0"), 1)
        self.assertEqual(compare_semver("1.0.0", "1.0.0"), 0)
        self.assertEqual(compare_semver("1.2.0", "1.1.9"), -1)

    def test_7_user_data_preserved_across_upgrades(self):
        with tempfile.TemporaryDirectory() as tmp:
            tp = Path(tmp)
            db = tp / "gini.db"
            users = tp / "users"
            store1 = MemoryStore(db, users_dir=users)
            sid = store1.get_or_create_session("usr_u1", None)
            store1.add_turn(sid, "user", "I live in Jaipur and I am building GINI.")
            store1.learn_from_message("usr_u1", "I live in Jaipur and I am building GINI.", account_name="Anmol")
            store1.close()

            # Simulate opening database after app binary upgrade
            store2 = MemoryStore(db, users_dir=users)
            facts = store2.list_facts("usr_u1")
            chats = store2.list_user_chats("usr_u1")
            ctx = store2.build_user_memory_context("usr_u1")
            store2.close()

            self.assertEqual(len(chats), 1)
            self.assertTrue(any("Jaipur" in f["value"] for f in facts))
            self.assertIn("Jaipur", ctx)

    def test_8_no_secrets_leaked_in_client_or_ci_files(self):
        secret_patterns = [
            re.compile(r"GOCSPX-[A-Za-z0-9_-]{10,}"),
            re.compile(r"ghp_[A-Za-z0-9]{20,}"),
            re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
        ]
        scan_dirs = [ROOT / "frontend", ROOT / "desktop", ROOT / "android", ROOT / ".github", ROOT / "docs"]
        for d in scan_dirs:
            if not d.is_dir():
                continue
            for p in d.rglob("*"):
                if not p.is_file() or p.suffix.lower() in (".png", ".ico", ".exe", ".apk", ".jks"):
                    continue
                if "node_modules" in p.parts or "dist" in p.parts or "build" in p.parts:
                    continue
                txt = p.read_text(encoding="utf-8", errors="replace")
                for pat in secret_patterns:
                    self.assertIsNone(pat.search(txt), f"Secret-like pattern matched in {p}")

    def test_9_named_guest_and_full_migration(self):
        with tempfile.TemporaryDirectory() as tmp:
            tp = Path(tmp)
            db = tp / "gini.db"
            users = tp / "users"
            auth = AuthStore(db)
            mem = MemoryStore(db, users_dir=users)
            try:
                with self.assertRaises(ValueError):
                    auth.create_guest(" ")

                g_tok, guest = auth.create_guest("Anmol Guest")
                self.assertTrue(guest["is_guest"])
                self.assertEqual(guest["name"], "Anmol Guest")
                self.assertEqual(auth.verify_token(g_tok)["name"], "Anmol Guest")

                gid = guest["id"]
                sid = mem.get_or_create_session(gid, None)
                mem.add_turn(sid, "user", "I live in Jaipur and I am building GINI.")
                mem.learn_from_message(gid, "I live in Jaipur and I am building GINI.", account_name="Anmol Guest")
                self.assertEqual(len(mem.list_user_chats(gid)), 1)

                os.environ.setdefault("GINI_GOOGLE_CLIENT_ID", "test-cid")
                os.environ.setdefault("GINI_GOOGLE_CLIENT_SECRET", "test-csec")
                url = auth.begin_google_oauth(
                    "http://127.0.0.1:3000/api/auth/google/callback",
                    mode="signup",
                    guest_user_id=gid,
                    guest_token=g_tok,
                )
                self.assertIn("accounts.google.com", url)

                uid = "usr_migrated_google"
                stats = mem.migrate_user_data(gid, uid)
                auth.revoke_token(g_tok)
                auth.delete_guest_user(gid)

                self.assertEqual(stats["sessions_moved"], 1)
                self.assertGreaterEqual(stats["facts_moved"], 2)
                self.assertEqual(mem.list_user_chats(gid), [])
                self.assertEqual(len(mem.list_user_chats(uid)), 1)
                self.assertIn("Jaipur", mem.build_user_memory_context(uid))
                self.assertIsNone(auth.verify_token(g_tok))
                self.assertFalse((users / gid).exists())
            finally:
                auth.close()
                mem.close()

    def test_10_local_password_auth_and_mobile_handoff(self):
        with tempfile.TemporaryDirectory() as tmp:
            tp = Path(tmp)
            db = tp / "gini.db"
            auth = AuthStore(db)
            try:
                tok, usr = auth.register_local("Anmol", "anmol_user", "secret123")
                self.assertEqual(usr["auth_provider"], "local")
                self.assertEqual(usr["name"], "Anmol")
                self.assertEqual(auth.verify_token(tok)["id"], usr["id"])

                with self.assertRaises(ValueError):
                    auth.login_local("anmol_user", "wrongpass")
                with self.assertRaises(ValueError):
                    auth.register_local("Dup", "anmol_user", "secret123")

                tok2, usr2 = auth.login_local("anmol_user", "secret123")
                self.assertEqual(usr2["id"], usr["id"])
                self.assertEqual(auth.verify_token(tok2)["id"], usr["id"])

                otc = auth.create_mobile_handoff(tok2, migrated=True)
                claimed = auth.consume_mobile_handoff(otc)
                self.assertEqual(claimed, (tok2, True))
                self.assertIsNone(auth.consume_mobile_handoff(otc))
            finally:
                auth.close()


if __name__ == "__main__":
    unittest.main()
