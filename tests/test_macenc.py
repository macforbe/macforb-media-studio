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
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
import urllib.parse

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


class TestMusicScan(MacencTest):
    """1.70.2: the scan every 10 minutes must not open songs it already knows about."""

    def setUp(self):
        super().setUp()
        import importlib
        from unittest import mock
        self.music = importlib.import_module("features.music")
        self.folder = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        self.cfg = {"watch_folders": {"movies": [], "tv": [], "music": [str(self.folder)]},
                    "music": {"enabled": True, "format": "opus", "bitrate": "192k"}}
        self.opened = []
        for target, name, value in (
                (core, "MUSIC_MIN_ENCODE_BYTES", 1000),
                (core, "music_preset", lambda cfg: (cfg["music"]["bitrate"], 15, "opus", "libopus")),
                (core, "read_done", lambda *a: {str(self.folder / "done.flac"): (9, 1)}),
                (core, "read_skipped", lambda *a: {}), (core, "queue_items", lambda *a: []),
                (core, "claimed_paths", lambda *a: set()), (core, "log_line", lambda *a: None),
                (core, "excluded", lambda path, cfg: self.opened.append(path) or ("never" if "never" in path else None)),
                (self.music, "estimate_encoded_size", self.estimate)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        for name, size in (("done.flac", 5000), ("old.opus", 5000), ("small.flac", 10), ("keep.flac", 5000),
                           ("worth.flac", 5000), ("never.flac", 5000)):
            (self.folder / name).write_bytes(b"x" * size)
        with core.db() as con:
            con.execute("DELETE FROM queue")
            con.execute("DROP TABLE IF EXISTS music_judged")

    def estimate(self, path, size, *rest):
        self.opened.append(path)
        return size if "keep" in path else size // 10

    def scan(self):
        self.opened.clear()
        summary = self.music.scan_music_folders(self.cfg)
        return summary, {os.path.basename(path) for path in self.opened}

    def test_opens_only_songs_it_does_not_know(self):
        summary, opened = self.scan()
        self.assertEqual(opened, {"keep.flac", "worth.flac", "never.flac"})
        self.assertEqual((summary["queued"], summary["small"], summary["already"]), (1, 1, 3))
        with core.db() as con:
            self.assertEqual([row[0] for row in con.execute("SELECT path FROM queue")], [str(self.folder / "worth.flac")])
        self.assertNotIn("keep.flac", self.scan()[1])

    def test_looks_again_when_the_song_or_the_settings_change(self):
        self.scan()
        (self.folder / "keep.flac").write_bytes(b"x" * 6000)
        self.assertIn("keep.flac", self.scan()[1])
        self.cfg["music"]["bitrate"] = "128k"
        self.assertIn("keep.flac", self.scan()[1])

    def test_reads_values_with_a_comma_after_them(self):
        from unittest import mock
        for said, length in (("258.733333,\n", 258.733333), ("400.48\n", 400.48), ("N/A\n", 0), ("", 0)):
            with mock.patch.object(self.music.subprocess, "run", lambda *a, **k: mock.Mock(stdout=said)):
                self.assertEqual(self.music.audio_length_seconds("x.flac"), length)
        with mock.patch.object(self.music.subprocess, "run", lambda *a, **k: mock.Mock(stdout="aac,\n")):
            self.assertEqual(self.music.audio_codec("x.m4a"), "aac")

    def test_an_error_does_not_block_later_scans(self):
        from unittest import mock
        with mock.patch.object(core, "video_files", lambda *a, **k: 1 / 0), self.assertRaises(ZeroDivisionError):
            self.music.scan_music_folders(self.cfg)
        self.assertFalse(self.music.scan_status()["running"])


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


class TestMovedFiles(MacencTest):
    """1.65.0: a video moved to another watch folder keeps its records instead of counting as deleted."""

    def setUp(self):
        super().setUp()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.old, self.new = pathlib.Path(temp.name) / "old", pathlib.Path(temp.name) / "new"
        for folder in (self.old, self.new):
            folder.mkdir()
            (folder / "keep.txt").write_text("x")      # not empty: the drive is mounted
        config = json.loads(core.CONFIG_FILE.read_text())
        config["watch_folders"] = {"movies": [], "tv": [str(self.old), str(self.new)], "music": []}
        config["scan"] = {"cleanup_limit": 2}
        core.CONFIG_FILE.write_text(json.dumps(config))
        core.STATE.mkdir(exist_ok=True)
        for file in (core.DONE, core.SKIPPED, core.CANDIDATES, core.DATA / "originals.tsv"):
            file.write_text("")
            self.addCleanup(file.unlink, missing_ok=True)
        with core.db() as con:
            con.execute("DELETE FROM files")
            core.meta_set(con, "seeded", 1)
            core.meta_set(con, "last_scan", 1)
        probe = unittest.mock.patch.object(core, "probe_verdict", return_value=("ok", "1080p", "SDR", "9000"))
        self.probe = probe.start()
        self.addCleanup(probe.stop)

    def know(self, path, size, verdict):
        with core.db() as con:
            con.execute("INSERT INTO files VALUES(?,?,?,?,?)", (str(path), size, 1.0, verdict, 1.0))

    def known(self):
        with core.db() as con:
            return {row[0]: row[1] for row in con.execute("SELECT path, verdict FROM files")}

    def put(self, name, size, folder=None):
        path = (folder or self.new) / name
        path.write_bytes(b"x" * size)
        return path

    def test_big_move_is_followed_and_cleanup_not_held(self):
        for i in range(5):
            self.know(self.old / f"E{i}.mkv", 100 + i, "small")
            self.put(f"E{i}.mkv", 100 + i)
        summary = core.full_rescan()
        self.assertEqual((summary["moved"], summary["vanished"], summary["new_backlog"]), (5, 0, 0))
        self.assertNotIn("cleanup_held", summary)
        self.assertEqual(self.known(), {str(self.new / f"E{i}.mkv"): "small" for i in range(5)})
        self.probe.assert_not_called()

    def test_moved_encode_is_not_offered_again(self):
        old, new = self.old / "Film.mkv", self.put("Film.mkv", 50)
        self.know(self.old / "Film.mp4", 200, "backlog")     # what it was before our encode
        core.DONE.write_text(f"{old}\t200\t50\n")
        (core.DATA / "originals.tsv").write_text(f"{old}\t200\tdetails\n")
        self.assertEqual(core.quick_scan(), 0)
        self.assertEqual(core.DONE.read_text(), f"{new}\t200\t50\n")
        self.assertEqual((core.DATA / "originals.tsv").read_text(), f"{new}\t200\tdetails\n")
        summary = core.full_rescan()
        self.assertEqual((summary["vanished"], summary["new_backlog"], summary["requeued"]), (0, 0, 0))

    def test_moved_then_encoded(self):
        done, backlog = "", ""
        for i in range(4):                                   # more than the limit
            self.know(self.old / f"E{i}.mkv", 200, "backlog")
            done += f"{self.put(f'E{i}.mkv', 50)}\t200\t50\n"
            backlog += f"1080p\tSDR\t9000\t{self.old / f'E{i}.mkv'}\n"
        core.DONE.write_text(done)
        core.CANDIDATES.write_text(backlog)
        summary = core.full_rescan()
        self.assertEqual((summary["moved"], summary["vanished"]), (4, 0))
        self.assertEqual(core.DONE.read_text(), done)
        self.assertEqual(core.read_candidates(), [])

    def test_backlog_queue_and_skipped_follow(self):
        old, new = self.old / "A.mkv", self.put("A.mkv", 70)
        self.know(old, 70, "backlog")
        core.CANDIDATES.write_text(f"1080p\tSDR\t9000\t{old}\n")
        core.SKIPPED.write_text(f"{old}\tduration mismatch\n")
        with core.db() as con:
            core.add_to_queue(con, str(old), "manual")
        core.full_rescan()
        self.assertEqual([c["path"] for c in core.read_candidates()], [str(new)])
        self.assertEqual(core.read_skipped(), {str(new): "duration mismatch"})
        with core.db() as con:
            self.assertEqual(con.execute("SELECT path, source FROM queue").fetchall(), [(str(new), "manual")])

    def test_other_size_or_two_copies_is_not_a_move(self):
        self.know(self.old / "A.mkv", 70, "small")
        self.put("A.mkv", 71)
        self.know(self.old / "B.mkv", 80, "small")
        self.put("B.mkv", 80)
        (self.new / "copy").mkdir()
        self.put("B.mkv", 80, self.new / "copy")
        summary = core.full_rescan()
        self.assertEqual((summary["moved"], summary["vanished"]), (0, 2))

    def test_real_deletes_are_still_held_back(self):
        for i in range(3):
            self.know(self.old / f"E{i}.mkv", 100, "small")
        summary = core.full_rescan()
        self.assertIn("cleanup_held", summary)
        self.assertEqual(len(self.known()), 3)

    def test_unmounted_drive_is_left_alone(self):
        self.know(self.old / "A.mkv", 70, "small")
        core.DONE.write_text(f"{self.old / 'A.mkv'}\t90\t70\n")
        self.put("A.mkv", 70)
        (self.old / "keep.txt").unlink()
        with unittest.mock.patch.object(core, "_on_separate_mount", return_value=False):
            summary = core.full_rescan()
        self.assertEqual((summary["moved"], summary["vanished"]), (0, 0))
        self.assertIn(str(self.old / "A.mkv"), core.read_done())


class TestConnections(MacencTest):
    """1.67.0, features/connections.py: a refused key is noticed, explained, and told once."""

    def setUp(self):
        super().setUp()
        import http.server, threading, macenc_features
        macenc_features.all_features()
        self.conn = sys.modules["macenc_feature_connections"]
        self.events = sys.modules["macenc_feature_events"]
        self.keys = {"Sonarr": "s" * 32, "Bazarr": "b" * 32}
        self.fail = {}
        self.urls = {}
        for name in self.keys:
            test = self

            class App(http.server.BaseHTTPRequestHandler):
                app = name

                def log_message(self, *args):
                    pass

                def do_GET(self):
                    code = test.fail.get(self.app) or (200 if self.headers.get("X-Api-Key") == test.keys[self.app] else 401)
                    if not self.path.startswith("/api/v3/" if self.app == "Sonarr" else "/api/system"):
                        code = 404
                    body = {"appName": "Sonarr"} if self.app == "Sonarr" else {"data": {"bazarr_version": "1"}}
                    self.send_response(code)
                    self.end_headers()
                    self.wfile.write(json.dumps(body).encode())
            server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), App)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
            self.urls[name] = f"http://127.0.0.1:{server.server_port}"
        core.STATE.mkdir(exist_ok=True)
        for file in (self.conn.told_file(), self.events.events_file()):
            file.unlink(missing_ok=True)
            self.addCleanup(file.unlink, missing_ok=True)
        self.conn._last.update(at=0, saved=None, results={}, missed={})
        self.save(bazarr={"enabled": True, "url": self.urls["Bazarr"], "api_key": self.keys["Bazarr"]},
                  arr={"radarr": {"url": "", "api_key": ""}, "config_dir": "",
                       "sonarr": {"url": self.urls["Sonarr"], "api_key": self.keys["Sonarr"]}})

    def save(self, **sections):
        config = json.loads(core.CONFIG_FILE.read_text())
        config.update(sections)
        core.CONFIG_FILE.write_text(json.dumps(config))

    def bazarr(self, **values):
        self.save(bazarr={"enabled": True, "url": self.urls["Bazarr"], "api_key": self.keys["Bazarr"], **values})

    def problems(self, force=True):
        return {item["app"]: item for item in self.conn.results(force) if item["problem"]}

    def titles(self):
        return [event["title"] for event in self.events.read_events()]

    def test_good_keys_are_quiet_and_unused_apps_left_out(self):
        self.assertEqual([item["app"] for item in self.conn.results()], ["sonarr", "bazarr"])
        self.assertEqual(self.problems(), {})
        self.assertEqual(self.titles(), [])

    def test_another_apps_key_is_named_and_the_key_never_shown(self):
        self.bazarr(api_key=self.keys["Sonarr"])
        found = self.problems(force=False)["bazarr"]
        self.assertEqual(found["state"], "key")
        self.assertIn("That's Sonarr's key", found["text"])
        everything = json.dumps(self.conn.api_connections({})) + json.dumps(self.events.read_events())
        self.assertNotIn(self.keys["Sonarr"], everything)
        self.assertNotIn(self.keys["Bazarr"], everything)

    def test_bell_gets_it_once_and_again_when_fixed(self):
        self.bazarr(api_key="old")
        self.problems(), self.problems()
        self.conn._last.update(at=0, saved=None, results={}, missed={})         # the dashboard restarts
        self.problems()
        self.assertEqual(self.titles(), ["Bazarr isn't accepting macenc's key"])
        self.bazarr()
        self.assertEqual(self.problems(force=False), {})                        # a new key is checked at once
        self.assertEqual(self.titles()[1:], ["Bazarr is connected again"])

    def test_offline_needs_two_misses(self):
        self.fail["Bazarr"] = 503
        self.assertEqual(self.problems(), {})
        self.assertEqual(self.problems()["bazarr"]["state"], "offline")
        self.fail.clear()
        self.assertEqual(self.problems(), {})
        self.assertEqual(len(self.titles()), 2)

    def test_address_of_another_app(self):
        self.bazarr(url=self.urls["Sonarr"])
        self.assertEqual(self.problems()["bazarr"]["state"], "address")

    def test_switched_off_is_not_checked(self):
        self.bazarr(api_key="old")
        self.problems()
        self.bazarr(api_key="old", enabled=False)
        self.assertEqual(self.problems(), {})
        self.assertEqual(self.conn.told(), {})

    def test_test_buttons(self):
        self.bazarr(api_key="old")
        self.assertFalse(self.conn.api_test({"app": "bazarr"})["ok"])
        self.assertTrue(self.conn.api_test({"app": "bazarr", "key": self.keys["Bazarr"]})["ok"])
        self.assertEqual(json.loads(core.CONFIG_FILE.read_text())["bazarr"]["api_key"], "old")     # testing saves nothing
        self.assertEqual(self.conn.api_arr_test({})["message"], "Radarr isn't set up. Sonarr is connected.")
        with self.assertRaises(ValueError):
            self.conn.api_test({"app": "bazarr", "url": "file:///etc/passwd"})


class TestSmartPause(MacencTest):
    """1.68.0, features/smart_pause.py: games and busy apps pause the right workers, and they carry on later."""
    GPUS = "gpu 0 GPU-x\ngpu 1 GPU-y\n"

    def setUp(self):
        super().setUp()
        import macenc_features
        macenc_features.all_features()
        self.sp = sys.modules["macenc_feature_smart_pause"]
        config = json.loads(core.CONFIG_FILE.read_text())
        config["workers"] = {
            "w1": {"machine": "m1", "gpu_uuid": "GPU-x", "unit": "media-encode@w1.service"},
            "w2": {"machine": "m1", "gpu_uuid": "GPU-y", "unit": "media-encode@w2.service"},
            "far": {"machine": "m2", "gpu_uuid": "GPU-z", "unit": "media-encode@far.service"}}
        config["machines"]["m2"] = {"type": "ssh", "name": "Other PC", "host": "h", "user": "u", "key": "k"}
        config["smart_pause"] = {"enabled": True, "games": True, "apps": True, "wait": 3, "names": ""}
        self.write(config)
        self.out = {"m1": "", "m2": ""}
        self.now = 1_000_000.0
        for target, name, value in (
                (self.sp, "run_script", lambda machine, text: self.out["m2" if machine["type"] == "ssh" else "m1"]),
                (self.sp.time, "time", lambda: self.now)):
            patch = unittest.mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.sp._seen.clear()
        self.sp._holding.clear()
        core.STATE.mkdir(exist_ok=True)
        self.sp.skip_file().unlink(missing_ok=True)
        self.addCleanup(self.sp.skip_file().unlink, missing_ok=True)

    def write(self, config):
        self.config = config
        core.CONFIG_FILE.write_text(json.dumps(config))

    def held(self, after=15, **out):
        """The workers paused after this many seconds, with this seen on each PC."""
        self.now += after
        self.out = {machine: self.GPUS + out.get(machine, "") + "done\n" for machine in ("m1", "m2")}
        cfg = core.load_config()
        return [worker for worker in ("w1", "w2", "far") if self.sp.hold_worker(worker, cfg)]

    def test_game_pauses_only_that_pc_then_carries_on(self):
        self.assertEqual(self.held(), [])
        self.assertEqual(self.held(m1="game sober\ngame GameMode\n"), ["w1", "w2"])
        self.assertIn("A game (sober) is running on This PC", self.sp.hold_worker("w1", core.load_config()))
        self.assertEqual(self.held(after=120), ["w1", "w2"])           # closed 2 minutes ago: still waiting
        self.assertEqual(self.held(after=90), [])
        self.assertEqual(self.held(m2="game Steam\n"), ["far"])

    def test_busy_app_pauses_only_its_card_and_not_for_one_blip(self):
        busy = "app 1 64 python3.13\n"
        self.assertEqual(self.held(m1=busy), [])
        self.assertEqual(self.held(), [])
        self.assertEqual(self.held(m1=busy), [])
        self.assertEqual(self.held(m1=busy), ["w2"])
        self.held(after=100)
        self.assertEqual(self.held(m1=busy), ["w2"])                   # one more sign of use keeps it waiting
        self.assertEqual(self.held(after=170), ["w2"])
        self.assertEqual(self.held(after=20), [])

    def test_a_pc_that_does_not_answer_never_pauses(self):
        self.out = {"m1": "", "m2": "gpu 0 GPU-z\ngame Steam\n"}        # cut off: no "done"
        self.now += 15
        for worker in ("w1", "far"):
            self.assertIsNone(self.sp.hold_worker(worker, core.load_config()))

    def test_switches_and_encode_anyway(self):
        game = "game Steam\n"
        self.assertEqual(self.held(m1=game), ["w1", "w2"])
        self.sp.api_skip({"on": True})
        self.assertEqual(self.held(m1=game), [])
        self.assertEqual(self.held(after=2 * 3600, m1=game), ["w1", "w2"])
        self.sp.api_skip({"on": True})
        self.sp.api_skip({"on": False})
        self.assertEqual(self.held(m1=game), ["w1", "w2"])
        self.config["smart_pause"]["games"] = False
        self.write(self.config)
        self.assertEqual(self.held(m1=game), [])
        self.config["smart_pause"].update(games=True, enabled=False)
        self.write(self.config)
        self.assertEqual(self.held(m1=game), [])

    def test_own_program_names(self):
        for bad in ("blender; rm x", "$(id)", "a`b`"):
            with self.assertRaises(ValueError):
                self.sp.validate({"names": bad}, {})
        section = {"names": " blender ,, my game"}
        self.sp.validate(section, {})
        self.assertEqual(section["names"], "blender, my game")
        self.assertIn("-e 'my game'", self.sp.script(self.sp.names(section)))

    def test_script_reads_the_tools_right(self):
        """The real shell lines, with stand-ins for nvidia-smi and ps."""
        with tempfile.TemporaryDirectory() as folder:
            tools = {
                "nvidia-smi": """case "$*" in *pmon*) cat <<'X'
# gpu         pid   type     sm    mem    enc    dec    jpg    ofa    command
# Idx           #    C/G      %      %      %      %      %      %    name
    0         11     C     90     20     60      -      -      -    ffmpeg
    1         12     C     55     20      -      -      -      -    python3
    0         13     C      5      -      -      -      -      -    idle-ai
    0         14     G     70      -      -      -      -      -    gnome-shell
X
;; *) printf '0, GPU-x\\n1, GPU-y\\n' ;; esac""",
                "ps": """case "$*" in *comm=*) printf 'bash\\nRetroArch\\n' ;; *-p*) echo 'Z:\\\\games\\\\Fun.exe -x' ;; *) echo 'reaper SteamLaunch AppId=570 -- x' ;; esac""",
                "pgrep": "exit 1"}
            for name, body in tools.items():
                tool = pathlib.Path(folder) / name
                tool.write_text("#!/bin/sh\n" + body + "\n")
                tool.chmod(0o755)
            output = subprocess.run(["sh", "-c", self.sp.script()], capture_output=True, text=True,
                                    env={**os.environ, "PATH": folder + ":" + os.environ["PATH"]}).stdout
        found = self.sp.parse(output)
        self.assertEqual(found["apps"], {"GPU-y": "python3"})
        self.assertEqual(sorted(found["games"]), ["RetroArch", "Steam", "Windows"])

    def test_guard_pauses_and_continues(self):
        import macenc_guard as guard
        folder = core.STATE / "w1"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "current.tsv").write_text("x")
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        paused, calls = [False], []

        def run(command, **options):
            calls.append(command[1:])
            paused[0] = command[1] == "pause"
        with unittest.mock.patch.object(guard, "systemctl", lambda *a: "active" if a[-1].startswith("media-encode@w1") else "inactive"), \
                unittest.mock.patch.object(guard, "is_paused", lambda unit: paused[0]), \
                unittest.mock.patch.object(guard, "plex_transcode_gpus", set), \
                unittest.mock.patch.object(guard.subprocess, "run", run):
            self.held(m1="game Steam\n")
            guard.tick({})
            self.assertEqual(self.sp.api_smart_pause({})["holding"][0]["worker"], "w1")
            self.held(after=200)
            guard.tick({})
        self.assertEqual(calls, [["pause", "w1"], ["resume", "w1"]])
        self.assertFalse((folder / "held").exists())


class TestCheckup(MacencTest):
    """1.69.0, features/checkup.py: damaged videos, duplicates, drives, and another try for files given up on."""

    def setUp(self):
        super().setUp()
        import macenc_features
        macenc_features.all_features()
        self.cu = sys.modules["macenc_feature_checkup"]
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = pathlib.Path(temp.name)
        config = json.loads(core.CONFIG_FILE.read_text())
        config["watch_folders"] = {"movies": [str(self.root / "movies")], "tv": [str(self.root / "tv")], "music": []}
        core.CONFIG_FILE.write_text(json.dumps(config))
        core.STATE.mkdir(exist_ok=True)
        for file in (core.DONE, core.SKIPPED):
            file.unlink(missing_ok=True)
            self.addCleanup(file.unlink, missing_ok=True)
        with self.cu.db() as con:
            con.executescript("DELETE FROM checkup; DELETE FROM checkup_space; DELETE FROM checkup_keep; DELETE FROM meta WHERE key LIKE 'checkup_%'")
        self.cu._files.update(at=0, folders=None, items=[])

    def add(self, name, content=b"x"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        self.cu._files["at"] = 0
        return str(path)

    def doubles(self):
        return [[os.path.relpath(item["path"], self.root) for item in group["files"]] for group in self.cu.duplicates()]

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg (GitHub's test machine has none)")
    def test_videos(self):
        good = str(self.root / "good.mkv")
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=24", "-f", "lavfi", "-i", "sine", "-t", "60",
                        "-c:v", "libx264", "-preset", "ultrafast", "-g", "48", "-c:a", "aac", good], check=True)
        data = pathlib.Path(good).read_bytes()
        self.assertEqual(self.cu.check_video(good), ("ok", ""))
        state, detail = self.cu.check_video(self.add("cut.mkv", data[:len(data) // 2]))
        self.assertEqual(state, "short")
        self.assertRegex(detail, r"^It stops after 0:\d\d of 1:00")
        self.assertEqual(self.cu.check_video(self.add("junk.mkv", b"not a video" * 999))[0], "broken")
        hurt = bytearray(data)
        for at in range(len(data) // 2, len(data) // 2 + 60000, 400):
            hurt[at:at + 40] = bytes(40)
        self.assertIn(self.cu.check_video(self.add("hurt.mkv", bytes(hurt)))[0], ("glitch", "short"))

    def test_harmless_messages_are_no_errors(self):
        answer = unittest.mock.Mock(stdout="frame=144\nout_time_us=6000000\n", stderr="[null @ 0x1] Application provided invalid, non "
                                    "monotonically increasing dts to muxer in stream 0: 1 >= 1\n[h264 @ 0x2] error while decoding MB 1 2\n")
        with unittest.mock.patch.object(self.cu.subprocess, "run", lambda *a, **k: answer):
            self.assertEqual(self.cu.play("x"), (6.0, ["[h264 @ 0x2] error while decoding MB 1 2"]))

    def test_result_is_forgotten_when_the_file_changes(self):
        path = self.add("movies/Film (2020)/Film (2020).mkv")
        self.assertEqual(self.cu.next_video(), path)
        self.cu.save_result(path, "ok", "")
        self.assertIsNone(self.cu.next_video())
        self.add("movies/Film (2020)/Film (2020).mkv", b"new file")
        self.assertEqual(self.cu.next_video(), path)

    def test_duplicates(self):
        big, small = b"x" * 90, b"x" * 40
        self.add("movies/Dune (2021)/Dune (2021) 2160p.mkv", big)
        self.add("movies/old/Dune (2021) {tmdb-1}/Dune (2021).mp4", small)
        self.add("movies/Dune (1984)/Dune (1984).mkv")                                   # another film
        self.add("movies/Alien (1979)/Alien (1979) Theatrical.mkv")                      # another cut
        self.add("movies/Alien (1979)/Alien (1979) Director's Cut.mkv")
        self.add("movies/Alien (1979)/Trailers/Alien (1979).mkv")
        self.add("tv/anime/JoJo (2012)/Season 4/JoJo - S04E08 - A.mkv", big)
        self.add("tv/JoJo {tvdb-1}/Season 4/JoJo - S04E08 - B.mkv", small)
        self.add("tv/JoJo {tvdb-1}/Season 4/JoJo - S04E08-E09 - C.mkv")                  # a double episode
        self.add("tv/Ghosts (2019)/Season 1/Ghosts - S01E01.mkv")                        # two shows, one name
        self.add("tv/Ghosts (2021)/Season 1/Ghosts - S01E01.mkv")
        self.add("tv/Ghosts/Season 1/Ghosts - S01E01.mkv")
        os.link(self.root / "movies/Dune (1984)/Dune (1984).mkv", self.root / "movies/Dune (1984)/Dune (1984) b.mkv")   # no extra space
        self.assertEqual(sorted(self.doubles()), [
            ["movies/Dune (2021)/Dune (2021) 2160p.mkv", "movies/old/Dune (2021) {tmdb-1}/Dune (2021).mp4"],
            ["tv/anime/JoJo (2012)/Season 4/JoJo - S04E08 - A.mkv", "tv/JoJo {tvdb-1}/Season 4/JoJo - S04E08 - B.mkv"]])
        self.assertEqual(self.cu.duplicates()[0]["extra"], 40)
        for group in self.cu.duplicates():
            self.cu.api_keep({"name": group["name"]})
        self.assertEqual(self.doubles(), [])

    def test_another_try_only_for_files_that_play(self):
        fine, bad, encoded = (self.add(f"movies/{name} (2020)/{name} (2020).mkv") for name in ("Fine", "Bad", "Encoded"))
        small = self.add("movies/Small (2020)/Small (2020).mkv")
        core.SKIPPED.write_text(f"\tprobe failed\n\tprobe failed\n{fine}\tffmpeg failed\n{bad}\tffmpeg failed (rc=1)\n"
                                f"{encoded}\tduration mismatch\n{small}\tsaving <15%\n")
        core.DONE.write_text(f"{encoded}\t10\t5\n")
        for path, state in ((fine, "ok"), (bad, "broken"), (encoded, "ok"), (small, "ok")):
            self.cu.save_result(path, state, "")
        self.assertEqual([item["path"] for item in self.cu.api_checkup({})["retry"]], [fine])
        with self.assertRaises(ValueError):
            self.cu.api_retry({"path": bad})
        self.cu.tick()
        self.assertNotIn("", core.read_skipped())
        self.cu.api_retry({})
        self.assertEqual([item["file"] for item in core.queue_items()], [fine])
        self.assertEqual(list(core.read_skipped()), [bad, encoded, small])
        self.assertTrue(core.SKIPPED.read_text().endswith("%\n"))                        # the next line still starts on its own
        self.assertEqual(self.cu.api_checkup({})["retry"], [])

    def test_runs_in_the_background_until_done_or_paused(self):
        for i in range(3):
            self.add(f"movies/Film {i} (2020)/Film {i} (2020).mkv")
        seen = []

        def check(path):
            seen.append(path)
            if len(seen) == 2:
                self.cu.api_run({"on": False})
            return "ok", ""
        with unittest.mock.patch.object(self.cu, "check_video", check):
            self.cu.start_work()
            self.assertEqual(seen, [])                                                    # off until someone starts it
            self.cu.api_run({"on": True})
            self.cu._work["thread"].join(20)
            self.assertEqual(len(seen), 2)
            self.cu.api_run({"on": True})
            self.cu._work["thread"].join(20)
        answer = self.cu.api_checkup({})
        self.assertEqual((answer["checked"], answer["total"], len(set(seen))), (3, 3, 3))

    def test_drive_forecast(self):
        self.add("movies/Film (2020)/Film (2020).mkv")
        (self.root / "tv").mkdir()
        gigabyte = 10 ** 9
        space = unittest.mock.Mock(f_bavail=200 * gigabyte, f_frsize=1, f_blocks=1000 * gigabyte)
        with unittest.mock.patch.object(self.cu.os, "statvfs", lambda folder: space):
            drive = self.cu.drives()[0]
            self.assertIsNone(drive["days_left"])                                         # no notes yet: no guess
            day = self.cu.day_text(time.time() - 10 * 86400)
            with self.cu.db() as con:
                con.execute("INSERT INTO checkup_space VALUES(?,?,?)", (day, drive["drive"], 400 * gigabyte))
            drive = self.cu.drives()[0]
            self.assertAlmostEqual(drive["days_left"], 10, delta=1.5)
            self.assertEqual(drive["state"], "bad")
            events = sys.modules["macenc_feature_events"]
            events.events_file().unlink(missing_ok=True)
            self.cu.note_space()
            self.cu.note_space()
            self.assertEqual(len(events.read_events()), 1)
            self.assertIn("is filling up", events.read_events()[0]["title"])


class TestMovieNight(MacencTest):
    """1.70.0, features/movie_night.py: picks fit the choices, and watched or seen movies stay out."""

    def setUp(self):
        super().setUp()
        import macenc_features, macenc_library
        macenc_features.all_features()
        self.mn = sys.modules["macenc_feature_movie_night"]
        with self.mn.db() as con:
            con.execute("DELETE FROM movie_night")
        self.movies = []
        for patch in (unittest.mock.patch.object(macenc_library, "movies", lambda: self.movies),
                      unittest.mock.patch.object(self.mn.os.path, "exists", lambda path: "gone" not in path)):
            patch.start()
            self.addCleanup(patch.stop)

    def add(self, title, runtime=100, cert="PG-13", genres=("Comedy",), **more):
        self.movies.append({"id": len(self.movies) + 1, "tmdb": 1000 + len(self.movies), "title": title, "year": 2020, "runtime": runtime,
                            "cert": cert, "genres": list(genres), "file": f"/m/{title}.mkv", "ratings": {"imdb": 7.0}, "collection": "",
                            "overview": "", "trailer": "", "has_poster": True, "res": "1080p", **more})

    def picks(self, **want):
        return sorted(item["title"] for item in self.mn.api_pick(want)["items"])

    def test_choices(self):
        self.add("Long", runtime=170)
        self.add("Cartoon", runtime=85, cert="G", genres=("Family",))
        self.add("Spooky", runtime=88, cert="PG", genres=("Horror",))
        self.add("Unrated", cert="")
        self.add("Short", runtime=12)
        self.add("No length", runtime=0, cert="R")
        self.add("Not here", file="")
        self.assertEqual(self.mn.api_pick({})["fits"], 5)
        self.assertEqual(self.picks(minutes=90), ["Cartoon", "Spooky"])
        self.assertEqual(self.picks(who="kids"), ["Cartoon"])                      # never horror or an unrated one for kids
        self.assertEqual(self.picks(who="teens"), ["Cartoon", "Long", "Spooky"])
        self.assertEqual(self.picks(mood="scare"), ["Spooky"])
        self.assertEqual(self.picks(mood="scare", who="kids"), [])
        self.assertEqual(len(self.picks(count=1)), 1)
        for wrong in ({"mood": "x"}, {"who": "x"}, {"minutes": 7}):
            with self.assertRaises(ValueError):
                self.mn.api_pick(wrong)

    def test_different_movies_each_time_and_missing_files_left_out(self):
        for i in range(6):
            self.add(f"Film {i}")
        self.add("gone")
        self.add("Film 0 again", tmdb=1000)                                        # a second copy of Film 0
        first = self.mn.api_pick({})["items"]
        second = self.mn.api_pick({"shown": [item["id"] for item in first]})["items"]
        self.assertEqual(len({item["id"] for item in first + second}), 6)
        everything = [movie["id"] for movie in self.movies]
        self.assertEqual(len(self.mn.api_pick({"shown": everything})["items"]), 3)  # all shown: start again

    def test_one_of_a_series_and_better_ones_more_often(self):
        for i in range(3):
            self.add(f"Saga {i}", collection="Saga")
        self.add("Other"), self.add("Another")
        for _ in range(20):
            self.assertLessEqual(sum("Saga" in title for title in self.picks()), 1)
        self.movies.clear()
        self.add("Good", ratings={"imdb": 9.0, "rottenTomatoes": 90.0}), self.add("Bad", ratings={"imdb": 3.0})
        drawn = [self.picks(count=1)[0] for _ in range(300)]
        self.assertGreater(drawn.count("Good"), 200)
        self.assertGreater(drawn.count("Bad"), 0)

    def test_watched_and_seen_stay_out(self):
        for name in ("A", "B", "C"):
            self.add(name)
        self.mn.api_mark({"id": 1, "what": "watch"})
        self.mn.api_mark({"id": 2, "what": "seen"})
        self.assertEqual(self.picks(), ["C"])
        self.mn.api_mark({"id": 1, "what": "undo"})
        self.assertEqual(self.picks(), ["A", "C"])
        self.mn.api_mark({"id": 1, "what": "watch"})
        with self.mn.db() as con:
            con.execute("UPDATE movie_night SET at = at - 400 * 86400")
        self.assertEqual(self.picks(), ["A", "C"])                                 # watched over a year ago: back in
        self.mn.api_reset({})
        self.assertEqual(len(self.picks()), 3)
        with self.assertRaises(ValueError):
            self.mn.api_mark({"id": 99, "what": "watch"})


class TestTryItFirst(MacencTest):
    """1.66.0, features/simple.py: only the test files are encoded, their originals are always kept, undo works."""

    def setUp(self):
        super().setUp()
        import macenc_features
        macenc_features.all_features()
        self.simple = sys.modules["macenc_feature_simple"]
        self.keep = sys.modules["macenc_feature_keep_originals"]
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.movies = pathlib.Path(temp.name)
        config = json.loads(core.CONFIG_FILE.read_text())
        config["watch_folders"] = {"movies": [str(self.movies)], "tv": [], "music": []}
        core.CONFIG_FILE.write_text(json.dumps(config))
        core.STATE.mkdir(exist_ok=True)
        records = [core.DONE, core.SKIPPED, core.CANDIDATES, core.TRIAL_FILE, core.DATA / "kept-originals.json",
                   core.DATA / "restored-originals.json"]
        for file in records:
            file.unlink(missing_ok=True)
            self.addCleanup(file.unlink, missing_ok=True)
        self.paths = []
        for i, size in enumerate((900, 300, 100, 200)):       # Film 2, 3 and 1 are the smallest
            folder = self.movies / f"Film {i} (2020)"
            folder.mkdir()
            path = folder / f"Film {i} (2020).mp4"
            path.write_bytes(b"o" * size)
            self.paths.append(str(path))
        core.CANDIDATES.write_text("".join(f"1080p\tSDR\t9000\t{path}\n" for path in self.paths))
        helper = unittest.mock.patch.object(self.keep.subprocess, "run")      # no Radarr/Plex calls
        helper.start()
        self.addCleanup(helper.stop)

    def encode(self, path):
        """What encode.sh does once an encode passed its checks."""
        final = os.path.splitext(path)[0] + ".mkv"
        size = os.path.getsize(path)
        held = self.keep.keep_original(path, final, 10, core.load_config())
        pathlib.Path(final).write_bytes(b"n" * 10)
        with core.DONE.open("a") as done:
            done.write(f"{final}\t{size}\t10\n")
        return held

    def test_only_trial_files_are_offered(self):
        with core.db() as con:
            core.add_to_queue(con, self.paths[0], "download")       # even the queue waits
        self.simple.start_trial({})
        offered = []
        while line := core.pick("w1", audio_ok=True):
            offered.append(line.split("\t")[-1])
            self.encode(offered[-1])
        self.assertEqual(sorted(offered), sorted(self.paths[1:]))
        self.assertEqual(self.simple.api_simple({})["trial"]["state"], "review")
        self.simple.answer_trial({"good": True})
        self.assertIsNone(core.trial())
        with core.db() as con:
            self.assertEqual(con.execute("SELECT path FROM queue").fetchall(), [(self.paths[0],)])

    def test_originals_are_kept_even_when_the_setting_is_off(self):
        self.assertFalse(core.load_config()["keep_originals"]["enabled"])
        self.assertIsNone(self.encode(self.paths[0]))
        self.simple.start_trial({})
        self.assertTrue(os.path.exists(self.encode(self.paths[1])))

    def test_cleanup_never_deletes_a_trial_original(self):
        self.simple.start_trial({})
        held = self.encode(self.paths[1])
        entries = json.loads(self.keep.store_file().read_text())
        entries[0]["at"] = 1                                         # very old, on a drive that is too full
        self.keep.store_file().write_text(json.dumps(entries))
        with unittest.mock.patch.object(self.keep, "free_bytes", return_value=0):
            self.keep.cleanup()
            self.assertTrue(os.path.exists(held))
            core.TRIAL_FILE.unlink()
            self.keep.cleanup()
        self.assertFalse(os.path.exists(held))

    def test_undo_restores_and_holds_everything(self):
        before = {path: pathlib.Path(path).read_bytes() for path in self.paths}
        self.simple.start_trial({})
        for path in self.paths[1:]:
            self.encode(path)
        self.assertNotIn("problem", self.simple.answer_trial({"good": False}))
        self.assertEqual({path: pathlib.Path(path).read_bytes() for path in self.paths}, before)
        self.assertEqual(list(self.movies.glob("*/*.mkv")), [])
        self.assertEqual(core.read_done(), {})
        self.assertEqual(core.pick("w1", audio_ok=True), "")         # nothing until the person decides
        self.simple.start_trial({})                                  # the same files again
        self.assertEqual(core.trial_files(), set(self.paths[1:]))
        self.assertIn(core.pick("w1", audio_ok=True).split("\t")[-1], self.paths[1:])

    def test_undo_waits_for_a_file_being_encoded(self):
        self.simple.start_trial({})
        with unittest.mock.patch.object(core, "claimed_paths", return_value={self.paths[1]}):
            with self.assertRaises(ValueError):
                self.simple.answer_trial({"good": False})
        self.assertEqual(core.trial()["state"], "running")

    def test_damaged_trial_file_encodes_nothing(self):
        core.TRIAL_FILE.write_text("{broken")
        self.assertEqual(core.pick("w1", audio_ok=True), "")

    def test_no_room_no_trial(self):
        full = unittest.mock.Mock(f_bavail=1, f_frsize=4096)
        with unittest.mock.patch.object(self.simple.os, "statvfs", return_value=full), self.assertRaises(ValueError):
            self.simple.start_trial({})
        self.assertIsNone(core.trial())

    def test_picture_choice(self):
        self.simple.save_picture({"choice": "quality"})
        self.assertEqual(core.load_config()["encode"]["preset"], "quality")
        with self.assertRaises(ValueError):
            self.simple.save_picture({"choice": "custom"})

    def test_new_install_defaults_leave_existing_installs_alone(self):
        mw.new_install_defaults()                                    # has a watch folder
        cfg = core.load_config()
        self.assertEqual((cfg["simple"]["view"], cfg["keep_originals"]["enabled"]), ("advanced", False))
        core.CONFIG_FILE.write_text("{}")
        mw.new_install_defaults()
        cfg = core.load_config()
        self.assertEqual((cfg["simple"]["view"], cfg["keep_originals"]["enabled"]), ("simple", True))


class TestPreflight(MacencTest):
    """features/preflight.py: the preview must reuse check.py's verdict and streams.py's keep rules."""

    def setUp(self):
        super().setUp()
        self.preflight = load_module("preflight_under_test", "features/preflight.py")
        self.cfg = json.loads(json.dumps(core.DEFAULTS))   # audio/subtitle/encode settings as shipped

    def probe_info(self):
        return {"format": {"duration": "5400", "bit_rate": "18000000"},
                "streams": [
                    {"codec_type": "video", "codec_name": "hevc", "width": 1920, "height": 1080,
                     "color_transfer": "bt709", "disposition": {}},
                    {"codec_type": "audio", "codec_name": "truehd", "channels": 6, "tags": {"language": "eng"}},
                    {"codec_type": "audio", "codec_name": "aac", "channels": 2, "tags": {"language": "fra"}},
                    {"codec_type": "audio", "codec_name": "aac", "channels": 2, "tags": {"language": "eng"},
                     "disposition": {"comment": 1}},
                    {"codec_type": "subtitle", "codec_name": "subrip", "tags": {"language": "eng"}},
                    {"codec_type": "subtitle", "codec_name": "ass", "tags": {"language": "fra"}},
                    {"codec_type": "subtitle", "codec_name": "subrip", "tags": {}},
                ]}

    def test_parse_check_output(self):
        pf = self.preflight
        self.assertEqual(pf.parse_check_output("1080p\tSDR\t12345\n"),
                         {"verdict": "encode", "resolution": "1080p", "hdr": "SDR", "bitrate_kbps": 12345})
        self.assertEqual(pf.parse_check_output("AUDIO\t4K\tHDR\t9000")["verdict"], "audio-only")
        self.assertEqual(pf.parse_check_output("SKIP\talready small (3000 kbps)")["reason"],
                         "already small (3000 kbps)")
        self.assertEqual(pf.parse_check_output("garbage")["verdict"], "unknown")

    def test_resolution_and_video_stream(self):
        pf = self.preflight
        self.assertEqual([pf.resolution_of(w) for w in (3840, 1920, 1280, 640)], ["4K", "1080p", "720p", "SD"])
        info = {"streams": [{"codec_type": "video", "disposition": {"attached_pic": 1}},
                             {"codec_type": "video", "codec_name": "hevc", "disposition": {}}]}
        self.assertEqual(pf.video_stream(info)["codec_name"], "hevc")

    def test_audio_plan_keeps_wanted_and_converts_lossless(self):
        plan = self.preflight.audio_plan(self.probe_info(), self.cfg)
        self.assertEqual(len(plan["kept"]), 1)                    # French and the commentary track go
        self.assertEqual(plan["dropped"], 2)
        kept = plan["kept"][0]
        self.assertEqual((kept["language"], kept["action"], kept["to"], kept["bitrate"]),
                         ("eng", "convert", "EAC3 5.1", "640k"))  # lossless -> EAC3 5.1 640k (MACENC.md)

    def test_audio_plan_never_goes_silent(self):
        info = {"streams": [{"codec_type": "audio", "codec_name": "aac", "channels": 2, "tags": {"language": "fra"}}]}
        plan = self.preflight.audio_plan(info, self.cfg)
        self.assertEqual(len(plan["kept"]), 1)
        self.assertEqual(plan["kept"][0]["language"], "fre")   # lang_code normalises "fra" -> "fre"

    def test_subtitle_plan(self):
        plan = self.preflight.subtitle_plan(self.probe_info(), self.cfg)
        self.assertEqual([s["language"] for s in plan["kept"]], ["eng", "untagged"])
        self.assertEqual(plan["dropped"], 1)

    def test_quality_targets_fall_back_to_core(self):
        with unittest.mock.patch.object(self.preflight.subprocess, "run", side_effect=OSError("no CLI")):
            targets = self.preflight.quality_targets("/tmp/x.mkv", "1080p", "SDR", self.cfg)
        self.assertEqual(targets["cq"], 28)                       # Balanced 1080p in ENCODE_PRESETS
        self.assertEqual(targets["min_saving"], 15)

    def test_api_preflight_rejects_missing_file(self):
        with self.assertRaises(ValueError):
            self.preflight.api_preflight({"path": ["/definitely/not/here.mkv"]})

    def test_api_preflight_on_unreadable_file_is_a_skip(self):
        answer = self.preflight.api_preflight({"path": [self.make_file()]})
        self.assertEqual(answer["verdict"], "skip")               # check.py: probe failed
        self.assertIsNone(answer["plan"])

    def test_feature_is_registered(self):
        self.assertEqual(self.preflight.FEATURE.name, "preflight")
        self.assertIn("/api/preflight", self.preflight.FEATURE.get)
        self.assertEqual(self.preflight.FEATURE.tab["label"], "Preview")


class TestCloudBackup(MacencTest):
    """cloud_backup.py (stdlib OAuth 2.0 + upload) and features/cloud_backup.py."""

    def setUp(self):
        super().setUp()
        import cloud_backup as cb
        self.cb = cb
        self.feature = load_module("cloud_backup_feature_under_test", "features/cloud_backup.py")
        with core.db() as con:
            pass

    def _store(self):
        return self.cb.TokenStore(core.DATA / "cloud-backup" / "tokens.json")

    def test_only_google_is_registered_and_only_drive_file_scope(self):
        self.assertEqual(self.cb.provider_ids(), ["google"])
        self.assertEqual(self.cb.PROVIDERS["google"].scopes,
                         ("https://www.googleapis.com/auth/drive.file",))
        with self.assertRaises(self.cb.CloudBackupError):
            self.cb.get_provider("dropbox")

    def test_load_providers_discovers_a_new_file_without_touching_core(self):
        with tempfile.TemporaryDirectory() as folder:
            pathlib.Path(folder, "example.py").write_text(
                "import cloud_backup\nfrom cloud_backup import CloudProvider\n"
                "class ExampleProvider(CloudProvider):\n"
                "    id = 'example'\n    title = 'Example cloud'\n"
                "    scopes = ('example:write',)\n"
                "PROVIDER = ExampleProvider()\n")
            pathlib.Path(folder, "_draft.py").write_text("PROVIDER = 'not a provider'\n")  # underscore: ignored
            pathlib.Path(folder, "broken.py").write_text("def broken(:\n")                # syntax error: skipped
            try:
                self.cb.load_providers(folder)
                self.assertEqual(self.cb.provider_ids(), ["example"])
                self.assertEqual(len(self.cb.PROVIDER_ERRORS), 1)
                self.assertIn("broken.py", self.cb.PROVIDER_ERRORS[0])
            finally:
                self.cb.load_providers()   # restore the real cloud_providers/ folder
        self.assertEqual(self.cb.provider_ids(), ["google"])
        self.assertEqual(self.cb.PROVIDER_ERRORS, [])

    def test_feature_drop_down_follows_discovery(self):
        field = next(f for f in self.feature.FEATURE.fields if f["key"] == "provider")
        self.assertEqual(field["options"], [["google", "Google Drive"]])

    def test_google_provider_has_setup_help_until_a_client_id_exists(self):
        provider = self.cb.PROVIDERS["google"]
        self.assertTrue(provider.setup_url.startswith("https://console.cloud.google.com/"))
        self.assertGreaterEqual(len(provider.setup_steps), 3)
        self.assertIn("Web application", " ".join(provider.setup_steps))
        status = self.feature.api_status({})   # nothing pasted in this test's config
        self.assertFalse(status["client_id_set"])
        self.assertFalse(status["configured"])
        self.assertFalse(status["needs_reauth"])
        self.assertEqual(status["setup"]["url"], provider.setup_url)
        self._store().set_needs_reauth()
        self.assertTrue(self.feature.api_status({})["needs_reauth"])
        self._store().clear_tokens()   # disconnect clears the flag too

    def test_token_store_is_mode_600(self):
        store = self._store()
        store.save_tokens({"access_token": "tok", "refresh_token": "ref", "expiry": 9999999999})
        self.assertEqual(store.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(store.load_tokens()["access_token"], "tok")

    def test_begin_device_authorization_saves_pending_and_returns_code(self):
        answer = {"device_code": "dev-1", "user_code": "ABCD-1234",
                  "verification_url": "https://google.com/device",
                  "verification_url_complete": "https://google.com/device?code=ABCD-1234",
                  "expires_in": 900, "interval": 5}
        # Google itself uses the redirect flow now; restore its device endpoint for this helper test.
        with unittest.mock.patch.object(self.cb.PROVIDERS["google"], "device_code_url",
                                        "https://oauth2.googleapis.com/device/code"), \
             unittest.mock.patch.object(self.cb, "_post_form", return_value=answer) as post:
            result = self.cb.begin_device_authorization("google", "client-1", self._store())
        self.assertEqual(post.call_args[0][0], "https://oauth2.googleapis.com/device/code")
        self.assertEqual(result["user_code"], "ABCD-1234")
        pending = self._store().load_pending()
        self.assertEqual((pending["kind"], pending["device_code"], pending["client_id"]),
                         ("device", "dev-1", "client-1"))

    def test_begin_device_authorization_needs_a_client_id(self):
        with self.assertRaises(self.cb.CloudBackupError):
            self.cb.begin_device_authorization("google", "", self._store())

    def test_poll_device_pending_then_connected(self):
        store = self._store()
        store.save_pending({"kind": "device", "client_id": "client-1", "device_code": "dev-1",
                            "expires": time.time() + 900, "interval": 5, "poll_after": 0})
        replies = [{"error": "authorization_pending"},
                   {"access_token": "tok", "refresh_token": "ref", "expires_in": 3600}]
        with unittest.mock.patch.object(self.cb, "_post_form", side_effect=replies):
            self.assertEqual(self.cb.poll_device_authorization("google", store), "pending")
            self.assertIsNotNone(store.load_pending())
            # the second poll is inside the interval, so it must not ask again
            self.assertEqual(self.cb.poll_device_authorization("google", store), "pending")
        # past the interval, the next poll connects and clears the pending login
        pending = store.load_pending()
        pending["poll_after"] = 0
        store.save_pending(pending)
        with unittest.mock.patch.object(self.cb, "_post_form", side_effect=[replies[1]]):
            self.assertEqual(self.cb.poll_device_authorization("google", store), "connected")
        self.assertEqual(store.load_tokens()["access_token"], "tok")
        self.assertIsNone(store.load_pending())

    def test_poll_device_expired_clears_pending(self):
        store = self._store()
        store.save_pending({"kind": "device", "client_id": "client-1", "device_code": "dev-1",
                            "expires": time.time() + 900, "interval": 5, "poll_after": 0})
        with unittest.mock.patch.object(self.cb, "_post_form", return_value={"error": "expired_token"}):
            with self.assertRaises(self.cb.CloudBackupError):
                self.cb.poll_device_authorization("google", store)
        self.assertIsNone(store.load_pending())

    def test_refresh_sends_no_secret_for_a_public_client(self):
        with unittest.mock.patch.object(self.cb, "_post_form", return_value={"access_token": "new"}) as post:
            tokens = self.cb.PROVIDERS["google"].refresh("ref-1", "client-1")
        sent = post.call_args[0][1]
        self.assertNotIn("client_secret", sent)
        self.assertEqual(sent["client_id"], "client-1")
        self.assertEqual(tokens["access_token"], "new")

    def test_refresh_invalid_grant_marks_needs_reauth(self):
        store = self._store()
        with unittest.mock.patch.object(self.cb.PROVIDERS["google"], "refresh",
                                         side_effect=self.cb.CloudBackupError(
                                             "The service refused the token request: invalid_grant")):
            with self.assertRaises(self.cb.CloudBackupError) as caught:
                self.cb.PROVIDERS["google"].fresh_credentials(
                    {"access_token": "old", "refresh_token": "ref", "expiry": time.time() - 10},
                    "client-1", token_store=store)
        self.assertIn("Connect Google Drive", str(caught.exception))
        self.assertTrue(store.needs_reauth())

    def test_refresh_success_saves_and_clears_needs_reauth(self):
        store = self._store()
        store.set_needs_reauth()
        with unittest.mock.patch.object(self.cb.PROVIDERS["google"], "refresh",
                                         return_value={"access_token": "new", "expires_in": 3600}):
            result = self.cb.PROVIDERS["google"].fresh_credentials(
                {"access_token": "old", "refresh_token": "ref", "expiry": time.time() - 10},
                "client-1", token_store=store)
        self.assertEqual((result["access_token"], result["refresh_token"]), ("new", "ref"))
        self.assertFalse(store.needs_reauth())
        self.assertEqual(store.load_tokens()["access_token"], "new")

    def test_google_upload_prunes_older_copies(self):
        calls = []
        def fake_http(method, url, data=None, headers=None, timeout=60):
            calls.append((method, url, data, headers))
            if "uploadType=multipart" in url:
                self.assertIn(b"macenc-backup-2026-12-23.tar.gz", data)
                self.assertIn(b"BACKUP BYTES", data)
                self.assertTrue(headers["Content-Type"].startswith("multipart/related; boundary="))
                return {"id": "file-new"}
            if method == "GET":
                return {"files": [{"id": f"old-{n}"} for n in range(4)]}
            self.assertEqual(method, "DELETE")
            return {}
        with tempfile.TemporaryDirectory() as scratch:
            path = pathlib.Path(scratch) / "macenc-backup-2026-12-23.tar.gz"
            path.write_bytes(b"BACKUP BYTES")
            with unittest.mock.patch.object(self.cb, "_http_json", fake_http):
                result = self.cb.PROVIDERS["google"].upload_file(
                    str(path), path.name,
                    {"access_token": "tok", "refresh_token": "ref", "expiry": time.time() + 3600},
                    keep=2, name_prefix="macenc-backup-")
        self.assertEqual((result["id"], result["pruned"]), ("file-new", 2))
        self.assertEqual([call[0] for call in calls], ["POST", "GET", "DELETE", "DELETE"])


    def test_feature_is_registered(self):
        feature = self.feature.FEATURE
        self.assertEqual(feature.name, "cloud_backup")
        self.assertIn("/api/cloud-backup/connect", feature.get)
        self.assertIn("/api/cloud-backup/callback", feature.public_get)
        self.assertIn("/api/cloud-backup/upload", feature.post)
        self.assertEqual([job["name"] for job in feature.jobs], ["nightly"])

    def test_validate_needs_id_secret_and_https_redirect(self):
        base = {"enabled": True, "provider": "google", "client_id": "", "client_secret": "", "redirect_uri": ""}
        with self.assertRaises(ValueError):
            self.feature.validate(base, {})
        with self.assertRaises(ValueError):
            self.feature.validate({**base, "client_id": "id", "client_secret": "s",
                                   "redirect_uri": "http://192.168.1.36/api/cloud-backup/callback"}, {})
        self.feature.validate({**base, "client_id": "id", "client_secret": "s",
                              "redirect_uri": "https://encode.macforbe.com/api/cloud-backup/callback"}, {})
        self.feature.validate({"enabled": False}, {})

    def test_begin_authorization_url_has_pkce_and_drive_file_scope(self):
        url = self.cb.begin_authorization("google", "client-1",
                                          "https://encode.example/api/cloud-backup/callback", self._store())
        query = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))
        pending = self._store().load_pending()
        expected = self.cb._base64_url(hashlib.sha256(pending["code_verifier"].encode()).digest())
        self.assertEqual(query["scope"], "https://www.googleapis.com/auth/drive.file")
        self.assertEqual((query["access_type"], query["code_challenge_method"], query["code_challenge"]),
                         ("offline", "S256", expected))
        self.assertEqual(query["state"], pending["state"])

    def test_complete_rejects_wrong_state_and_clears_pending(self):
        store = self._store()
        store.save_pending({"state": "right-state", "code_verifier": "verifier", "expires": time.time() + 600})
        with self.assertRaises(self.cb.CloudBackupError):
            self.cb.complete_authorization("google", "id", "secret",
                                          "https://example/api", "code", "wrong-state", store)
        self.assertIsNone(store.load_pending())

    def test_complete_saves_tokens_on_success(self):
        store = self._store()
        store.save_pending({"state": "state-1", "code_verifier": "verifier-1", "expires": time.time() + 600})
        with unittest.mock.patch.object(self.cb.PROVIDERS["google"], "exchange_code",
                                         return_value={"access_token": "tok", "refresh_token": "ref"}) as trade:
            self.cb.complete_authorization("google", "id", "secret", "https://example/api", "code-1", "state-1", store)
        trade.assert_called_once()
        self.assertEqual(store.load_tokens()["access_token"], "tok")

    def test_connect_returns_302_and_stores_pending(self):
        (core.DATA / "config.json").write_text(json.dumps({
            "cloud_backup": {"enabled": True, "provider": "google", "client_id": "client-1",
                             "client_secret": "secret-1",
                             "redirect_uri": "https://encode.macforbe.com/api/cloud-backup/callback"}}))
        code, body = self.feature.api_connect({})
        self.assertEqual(code, 302)
        self.assertTrue(body.headers[0][1].startswith("https://accounts.google.com/"))
        self.assertIsNotNone(self._store().load_pending())

    def test_connect_without_client_setup_is_a_plain_error(self):
        with self.assertRaises(ValueError):
            self.feature.api_connect({})   # nothing pasted in this test's config

    def test_callback_rejects_bad_state_without_login(self):
        code, body = self.feature.api_callback({"state": ["nope"]}, False, {})
        self.assertEqual(code, 200)   # public route: no session cookie survives the provider redirect
        self.assertIn(b"failed", body.body)

    def test_callback_redirects_home_on_success(self):
        with unittest.mock.patch.object(self.cb, "complete_authorization", return_value={"access_token": "tok"}):
            code, body = self.feature.api_callback({"code": ["c"], "state": ["s"]}, False, {})
        self.assertEqual((code, body.headers[0]), (302, ("Location", "/")))

    def test_upload_and_scheduled_upload_do_nothing_when_off(self):
        with self.assertRaises(ValueError):
            self.feature.post_upload({})
        self.feature.scheduled_upload()   # cloud_backup off by default: no error, no upload

    def _fresh_tokens(self, store):
        store.save_tokens({"access_token": "tok", "refresh_token": "ref", "expiry": time.time() + 3600})
        return store.load_tokens()

    def test_google_list_files_queries_drive_file_backups(self):
        store = self._store()
        tokens = self._fresh_tokens(store)
        with unittest.mock.patch.object(self.cb, "_http_json", return_value={
                "files": [{"id": "f1", "name": "macenc-backup-2026-12-23.tar.gz", "size": "1234567",
                           "createdTime": "2026-12-23T03:30:00Z"}]}) as call:
            files = self.cb.PROVIDERS["google"].list_files(tokens, "macenc-backup-",
                                                           client_id="c", client_secret="s", token_store=store)
        self.assertEqual(files, [{"id": "f1", "name": "macenc-backup-2026-12-23.tar.gz",
                                  "size": 1234567, "created_at": "2026-12-23T03:30:00Z"}])
        self.assertIn("name+contains+%27macenc-backup-%27", call.call_args.args[1])

    def test_google_download_file_writes_the_bytes(self):
        with tempfile.TemporaryDirectory() as folder:
            dest = pathlib.Path(folder) / "macenc-backup-2026-12-23.tar.gz"
            with unittest.mock.patch.object(self.cb, "_http_bytes", return_value=b"fake-gzip"):
                result = self.cb.PROVIDERS["google"].download_file(
                    dest, "f1", self._fresh_tokens(self._store()), client_id="c", client_secret="s")
            self.assertEqual(dest.read_bytes(), b"fake-gzip")
            self.assertEqual(result, {"id": "f1", "name": dest.name, "size": 9})

    def _configure_with_backup_folder(self, folder):
        (core.DATA / "config.json").write_text(json.dumps({
            "cloud_backup": {"enabled": True, "provider": "google", "client_id": "client-1",
                             "client_secret": "secret-1",
                             "redirect_uri": "https://encode.macforbe.com/api/cloud-backup/callback"},
            "backup": {"folder": str(folder)}}))
        self._fresh_tokens(self._store())

    def test_feature_download_lands_in_backup_folder_and_is_checked(self):
        with tempfile.TemporaryDirectory() as folder:
            self._configure_with_backup_folder(folder)
            with unittest.mock.patch.object(self.cb, "_http_json", return_value={
                    "files": [{"id": "f1", "name": "macenc-backup-2026-12-23.tar.gz", "size": "9",
                               "createdTime": "2026-12-23T03:30:00Z"}]}), \
                 unittest.mock.patch.object(self.cb, "_http_bytes", return_value=b"fake-gzip"), \
                 unittest.mock.patch.object(backup, "verify_backup", return_value={"ok": True, "problems": []}):
                result = self.feature.post_download({"file_id": "f1"})
            self.assertIn("passed its check", result["message"])
            self.assertEqual((pathlib.Path(folder) / "macenc-backup-2026-12-23.tar.gz").read_bytes(), b"fake-gzip")

    def test_feature_download_refuses_a_second_copy_and_a_foreign_name(self):
        with tempfile.TemporaryDirectory() as folder:
            self._configure_with_backup_folder(folder)
            (pathlib.Path(folder) / "macenc-backup-2026-12-23.tar.gz").write_bytes(b"already here")
            with unittest.mock.patch.object(self.cb, "_http_json", return_value={
                    "files": [{"id": "f1", "name": "macenc-backup-2026-12-23.tar.gz", "size": "9",
                               "createdTime": "2026-12-23T03:30:00Z"}]}):
                with self.assertRaises(ValueError):
                    self.feature.post_download({"file_id": "f1"})
            with unittest.mock.patch.object(self.cb, "_http_json", return_value={
                    "files": [{"id": "f2", "name": "someone-elses.tar.gz", "size": "9",
                               "createdTime": "2026-12-23T03:30:00Z"}]}):
                with self.assertRaises(ValueError):
                    self.feature.post_download({"file_id": "f2"})

    def test_feature_download_routes_are_registered(self):
        self.assertIn("/api/cloud-backup/files", self.feature.FEATURE.get)
        self.assertIn("/api/cloud-backup/download", self.feature.FEATURE.post)


if __name__ == "__main__":
    unittest.main()

