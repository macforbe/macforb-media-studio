"""Unit tests for macenc (stdlib unittest only: no network, no real media).

Run from the repository root:
    python3 -m unittest discover -s tests -v

MACENC_DATA is pointed at a throwaway folder before macenc_core is imported,
so nothing here touches the live install.
"""
import hashlib
import importlib.util
import json
import os
import pathlib
import secrets
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

os.environ["MACENC_DATA"] = tempfile.mkdtemp(prefix="macenc-tests-")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import macenc_core as core  # noqa: E402
import macenc_backup as backup  # noqa: E402


def load_module(name, relative_path):
    spec = importlib.util.spec_from_file_location(name, pathlib.Path(__file__).resolve().parents[1] / relative_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mw = load_module("macenc_web_under_test", "web/macenc_web.py")
doctor = load_module("macenc_doctor_under_test", "macenc_doctor.py")


class MacencTest(unittest.TestCase):
    def setUp(self):
        # Minimal config: one local worker, one watch folder, no *arr, quarantine on.
        (core.DATA / "config.json").write_text(json.dumps({
            "workers": {"w1": {"machine": "m1", "gpu_uuid": "GPU-x", "unit": "media-encode@w1.service"}},
            "machines": {"m1": {"type": "local", "name": "This PC"}},
            "watch_folders": {"movies": ["/tmp/macenc-test-media"], "tv": [], "music": []},
            "arr": {"radarr": {"url": "", "api_key": ""}, "sonarr": {"url": "", "api_key": ""}, "config_dir": ""},
            "quarantine": {"max_attempts": 3, "delete_and_redownload": False},
        }))
        with core.db() as con:
            for table in ("attempts", "audit", "queue", "sessions"):
                con.execute(f"DELETE FROM {table}")

    def make_file(self, name="Bad.Movie (2020).mkv", content=b"FAKE VIDEO" * 100):
        folder = pathlib.Path("/tmp/macenc-test-media")
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        path.write_bytes(content)
        return str(path)


class TestMusicArgs(MacencTest):
    def args(self, fmt="opus", channels="keep", source_channels=None):
        cfg = {"music": {"format": fmt, "bitrate": "192k", "sample_rate": "keep", "channels": channels}}
        return core.music_args(cfg, source_channels)

    def test_multichannel_source_downmixes_for_opus_and_mp3(self):
        self.assertIn("-ac", self.args("opus", source_channels=6))
        self.assertIn("-ac", self.args("mp3", source_channels=6))

    def test_stereo_source_and_aac_flac_keep_channels(self):
        self.assertNotIn("-ac", self.args("opus", source_channels=2))
        self.assertNotIn("-ac", self.args("aac", source_channels=6))
        self.assertNotIn("-ac", self.args("flac", source_channels=6))

    def test_explicit_channels_win(self):
        self.assertEqual(self.args("opus", channels="mono", source_channels=6)[-1], "1")
        self.assertEqual(self.args("opus", channels="stereo", source_channels=2)[-1], "2")


class TestQuarantine(MacencTest):
    def test_retry_then_quarantine(self):
        path = self.make_file()
        self.assertEqual(core.record_failure(path, "ffmpeg failed (rc=234)"), "retrying")
        self.assertEqual(core.record_failure(path, "ffmpeg failed (rc=234)"), "retrying")
        self.assertEqual(core.record_failure(path, "ffmpeg failed (rc=234)"), "quarantined")
        self.assertEqual(core.quarantined_list()[0]["attempts"], 3)

    def test_pick_holds_quarantined_until_file_changes(self):
        path = self.make_file()
        for _ in range(3):
            core.record_failure(path, "ffmpeg failed")
        candidates = "/tmp/macenc-test-candidates.tsv"
        pathlib.Path(candidates).write_text(f"1080p\t0\t5000\t{path}\n")
        self.assertEqual(core.pick("w1", candidates, audio_ok=True), "")
        with open(path, "ab") as handle:
            handle.write(b"CHANGED")
        self.assertTrue(core.pick("w1", candidates, audio_ok=True).startswith("BACKLOG\t"))
        self.assertEqual(core.quarantined_list(), [])

    def test_arr_action_keeps_file_when_delete_is_off(self):
        path = self.make_file()
        for _ in range(3):
            core.record_failure(path, "ffmpeg failed")
        self.assertIn("off", core.quarantine_arr_action(path))
        self.assertTrue(os.path.exists(path))


class TestAudit(MacencTest):
    def test_audit_records_newest_first(self):
        core.audit("settings saved", "encode, plex")
        core.audit("worker start", "w1")
        items = core.audit_list()
        self.assertEqual([item["event"] for item in items], ["worker start", "settings saved"])
        self.assertEqual(items[0]["detail"], "w1")

class TestSecurity(MacencTest):
    def cookie(self, peer, proto):
        handler = mw.Handler.__new__(mw.Handler)
        handler.client_address = (peer, 12345)
        handler.headers = {"X-Forwarded-Proto": proto} if proto else {}
        return handler.session_cookie("tok", 3600)[1]

    def test_secure_cookie_only_from_trusted_proxy(self):
        self.assertTrue(self.cookie("172.18.0.1", "https").endswith("; Secure"))
        self.assertNotIn("Secure", self.cookie("192.168.1.50", "https"))

    def test_old_scrypt_hash_verifies_and_upgrades(self):
        import base64
        auth_file = core.DATA / "web" / "auth-test.json"
        mw.AUTH_FILE = auth_file
        salt = secrets.token_bytes(16)
        old = hashlib.scrypt(b"correct-horse-42", salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
        auth_file.parent.mkdir(parents=True, exist_ok=True)
        auth_file.write_text(json.dumps({"username": "mike", "salt": base64.b64encode(salt).decode(),
                                         "hash": base64.b64encode(old).decode()}))
        account = mw.Accounts()
        self.assertFalse(account.check("mike", "wrong"))
        self.assertTrue(account.check("mike", "correct-horse-42"))
        self.assertEqual(json.loads(auth_file.read_text()).get("scrypt_n"), mw.SCRYPT_N)
        self.assertTrue(account.check("mike", "correct-horse-42"))

    def test_machine_key_must_live_in_keys_or_ssh_and_be_600(self):
        keys = core.DATA / "keys"
        keys.mkdir(parents=True, exist_ok=True)
        good = keys / "testkey"
        good.write_text("FAKE\n")
        os.chmod(good, 0o600)
        data = {"name": "Test", "host": "192.168.1.132", "user": "macforb", "tmp": "/mnt/fast/macenc", "key": str(good)}
        self.assertEqual(mw.machine_from(data)["key"], str(good))
        outside = pathlib.Path("/tmp/macenc-test-outside-key")
        outside.write_text("FAKE\n")
        os.chmod(outside, 0o600)
        with self.assertRaises(ValueError):
            mw.machine_from({**data, "key": str(outside)})


class TestBackupAndTempGuard(MacencTest):
    def test_backup_verify_and_truncated_backup(self):
        with core.db() as con:
            pass
        self.assertTrue(backup.backup_now().startswith("Backup saved:"))
        self.assertTrue(backup.verify_latest()["ok"])
        original = core.DATA / "backups" / backup.verify_latest()["name"]
        truncated = core.DATA / "backups" / "truncated.tar.gz"
        data = original.read_bytes()
        truncated.write_bytes(data[: len(data) // 3])
        result = backup.verify_backup(truncated)
        self.assertFalse(result["ok"])          # reports, never raises

    def test_doctor_backup_check(self):
        with core.db() as con:
            pass
        backup.backup_now()
        item = doctor.backup_checks(core.load_config())[0]
        self.assertEqual(item["state"], "ok")

    def test_temp_min_free_cli(self):
        core_file = str(pathlib.Path(__file__).resolve().parents[1] / "macenc_core.py")

        def cli(env_data):
            return subprocess.run([sys.executable, "-I", core_file, "temp-min-free"],
                                  capture_output=True, text=True, env=env_data).stdout.strip()
        env = dict(os.environ, MACENC_DATA=str(core.DATA))
        self.assertEqual(cli(env), "20 30")     # defaults from features/temp_guard.py
        (core.DATA / "config.json").write_text(json.dumps({"temp_guard": {"enabled": True, "min_free_gb": 12, "resume_margin_gb": 8}}))
        self.assertEqual(cli(env), "12 20")
        (core.DATA / "config.json").write_text(json.dumps({"temp_guard": {"enabled": False}}))
        self.assertEqual(cli(env), "")


class TestCSPHardening(unittest.TestCase):
    """1.54.0: no inline scripts, so the CSP can drop 'unsafe-inline' for script-src."""

    def setUp(self):
        self.root = pathlib.Path(__file__).resolve().parents[1]

    def read(self, relative):
        return (self.root / relative).read_text()

    def test_index_html_has_no_inline_script_or_style(self):
        html = self.read("web/index.html")
        self.assertNotIn("<script>", html)
        self.assertNotIn("<style>", html)
        for src in ("/app-head.js", "/app.js", "/app.css"):
            self.assertIn(f'href="{src}"' if src.endswith(".css") else f'src="{src}"', html)

    def test_csp_allows_no_inline_scripts(self):
        web = self.read("web/macenc_web.py")
        self.assertIn("script-src 'self'", web)
        self.assertNotIn("script-src 'self' 'unsafe-inline'", web)

    def test_app_files_exist_and_are_servable_pre_login(self):
        for path, (file_name, _ctype) in mw.APP_FILES.items():
            self.assertTrue((mw.WEB / file_name).is_file(), f"{path} -> {file_name}")

    def test_no_inline_onerror_handlers(self):
        files = ["web/app.js", "web/app-head.js", "web/features/legal-page.js",
                 "web/features/music.js", "web/features/details.js", "web/features/search.js"]
        for relative in files:
            self.assertNotIn('onerror="this.', self.read(relative), relative)
        self.assertIn('data-onerror', self.read("web/app.js"))

    def test_new_files_are_tracked_and_shipped(self):
        self.assertIn("!/web/app.js", self.read(".gitignore"))
        self.assertIn("web/app.js", self.read("make-release.sh"))
        # legal-page.js is covered by the web/features/*.js globs in both files
        self.assertIn("!/web/features/*.js", self.read(".gitignore"))
        self.assertIn("web/features/*.js", self.read("make-release.sh"))


class TestOfflineFolders(MacencTest):
    """1.54.1: an empty folder on a mounted drive (or a music folder the video-only
    rescan never sees) is not an unmounted drive."""

    def offline_for(self, folder, mounted):
        with core.db() as con:
            con.execute("DELETE FROM files")   # nothing known, so cleanup stops at the flag check
            con.commit()
            cfg = {"watch_folders": {"movies": [folder], "tv": [], "music": []},
                   "scan": {"cleanup_limit": 20}}
            summary = {}
            with unittest.mock.patch.object(core, "_on_separate_mount", return_value=mounted):
                core.cleanup_missing(con, cfg, set(), {}, {}, summary)
            return summary["offline_folders"]

    def test_empty_folder_on_a_mount_is_not_offline(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(self.offline_for(folder, mounted=True), [])

    def test_empty_folder_on_root_filesystem_is_offline(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(self.offline_for(folder, mounted=False), [folder])

    def test_missing_folder_is_offline(self):
        missing = str(pathlib.Path(tempfile.gettempdir()) / "macenc-no-such-folder")
        self.assertEqual(self.offline_for(missing, mounted=True), [missing])

    def test_separate_mount_helper(self):
        self.assertTrue(core._on_separate_mount("/dev/shm"))        # tmpfs mount
        self.assertFalse(core._on_separate_mount("/definitely-not-here"))


if __name__ == "__main__":
    unittest.main()

