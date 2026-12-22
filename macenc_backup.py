#!/usr/bin/env python3
"""Nightly backup of macenc's settings and history (since 1.20.0, Settings → Backup).

Every night at the time set (default 03:30) the web service writes
  <backup folder>/macenc-backup-YYYY-MM-DD.tar.gz
and keeps the newest N (default 14). It holds everything needed to set macenc up again:
config.json, the login file, the SSH key, the database (copied safely while in use), the
backlog and results lists and the path map. It contains secrets (API keys, the login and
the SSH key), so the folder and files can only be read by this user (modes 700 / 600).
Restore: stop macenc, unpack the archive into the install folder, start macenc.

Command line:  macenc_backup.py now
"""
import os, sqlite3, sys, tarfile, tempfile, time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import macenc_core as core  # noqa: E402

FILES = ["config.json", "web/auth.json", "keys/id_ed25519", "keys/id_ed25519.pub", "candidates.tsv", "done.tsv",
         "skipped.tsv", "originals.tsv", "kept-originals.json", "restored-originals.json", "encoded-details.tsv", "pathmap.conf", "workers.conf",
         "title-quality.json"]


def _make_archive(target, cfg):
    """Write one backup archive to target (atomically, owner-only). Used by backup_now
    and by restore_backup's pre-restore safety copy."""
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(".part")
    with tempfile.TemporaryDirectory() as scratch:
        # sqlite's own backup copies a consistent database even while the workers write to it
        database_copy = Path(scratch) / "macenc.db"
        with sqlite3.connect(core.DB_FILE, timeout=30) as source, sqlite3.connect(database_copy) as copy:
            source.backup(copy)
        old_mask = os.umask(0o077)                  # the archive holds secrets: owner-only from the start
        try:
            with tarfile.open(partial, "w:gz") as archive:
                archive.add(database_copy, arcname="macenc.db")
                for name in FILES:
                    if (core.DATA / name).exists():
                        archive.add(core.DATA / name, arcname=name)
        finally:
            os.umask(old_mask)
    os.chmod(partial, 0o600)
    partial.replace(target)
    return target


def backup_now(cfg=None):
    """Write one backup and remove the oldest beyond the number to keep. Returns a message."""
    cfg = cfg or core.load_config()
    folder = Path(cfg["backup"]["folder"]).expanduser()
    folder.mkdir(parents=True, exist_ok=True)
    os.chmod(folder, 0o700)
    target = _make_archive(folder / f"macenc-backup-{time.strftime('%Y-%m-%d')}.tar.gz", cfg)
    keep = max(1, int(cfg["backup"].get("keep", 14)))
    old_backups = sorted(folder.glob("macenc-backup-*.tar.gz"))[:-keep]
    for old in old_backups:
        old.unlink()
    with core.db() as con:
        core.meta_set(con, "last_backup", time.time())
        core.meta_set(con, "last_backup_file", str(target))
    return f"Backup saved: {target} ({target.stat().st_size / 1e6:.1f} MB)" + (f", {len(old_backups)} old one(s) removed" if old_backups else "")


def backups(cfg=None):
    """The backups in the folder, newest first: [{name, size, at}]."""
    cfg = cfg or core.load_config()
    folder = Path(cfg["backup"]["folder"]).expanduser()
    try:
        return [{"name": item.name, "size": item.stat().st_size, "at": item.stat().st_mtime}
                for item in sorted(folder.glob("macenc-backup-*.tar.gz"), reverse=True)]
    except OSError:
        return []


# ----------------------------------------------------------- verify / restore (1.50.0) ---
def verify_backup(path):
    """Check one backup archive read-only. Never raises: {name, ok, problems, has_db, size}."""
    import hashlib, json
    path = Path(path)
    result = {"name": path.name, "ok": False, "problems": [], "has_db": False, "size": 0}
    try:
        result["size"] = path.stat().st_size
    except OSError as error:
        result["problems"].append(f"can't read it: {error}")
        return result
    if not result["size"]:
        result["problems"].append("the file is empty")
        return result
    try:
        with tempfile.TemporaryDirectory() as scratch:
            with tarfile.open(path, "r:gz") as archive:
                archive.extractall(scratch, filter="data")   # rejects ../ and absolute members
            extracted = Path(scratch)
            database = extracted / "macenc.db"
            if not database.is_file():
                result["problems"].append("no macenc.db in the archive")
            else:
                result["has_db"] = True
                try:
                    with sqlite3.connect(f"file:{database}?mode=ro", uri=True, timeout=10) as con:
                        if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                            result["problems"].append("macenc.db fails PRAGMA integrity_check")
                        tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                        missing = {"queue", "files", "meta"} - tables
                        if missing:
                            result["problems"].append(f"macenc.db is missing tables: {', '.join(sorted(missing))}")
                except sqlite3.Error as error:
                    result["problems"].append(f"macenc.db can't be opened: {error}")
            for name in ("config.json", "web/auth.json"):
                if (extracted / name).is_file():
                    try:
                        json.loads((extracted / name).read_text())
                    except (OSError, ValueError):
                        result["problems"].append(f"{name} in the archive is not valid JSON")
            with open(path, "rb") as handle:
                result["sha256"] = hashlib.sha256(handle.read()).hexdigest()
    except Exception as error:   # EOFError from a truncated gzip, TarError, OSError: never raise
        result["problems"].append(f"can't unpack it: {error}")
    result["ok"] = not result["problems"]
    return result


def verify_latest(cfg=None):
    """Verify the newest backup, or report that there is none yet."""
    items = backups(cfg)
    if not items:
        return {"name": "", "ok": False, "problems": ["no backups yet"], "has_db": False, "size": 0}
    folder = Path((cfg or core.load_config())["backup"]["folder"]).expanduser()
    return verify_backup(folder / items[0]["name"])


def _backup_path(name, cfg):
    """Resolve a backup name to a file inside the backup folder, or raise ValueError."""
    import re
    if not re.fullmatch(r"macenc-backup-\d{4}-\d{2}-\d{2}\.tar\.gz", name or ""):
        raise ValueError("That isn't a macenc backup file.")
    path = Path(cfg["backup"]["folder"]).expanduser() / name
    if not path.is_file():
        raise ValueError("That backup file isn't there any more.")
    return path


def restore_backup(name, cfg=None):
    """Restore one backup over the live data. Verifies first, saves a safety copy of the
    current state, and refuses while a worker is running. Raises ValueError in plain
    English; returns a message on success. The caller should restart the dashboard."""
    cfg = cfg or core.load_config()
    path = _backup_path(name, cfg)
    check = verify_backup(path)
    if not check["ok"]:
        raise ValueError("That backup failed its check (" + "; ".join(check["problems"]) + ") — refusing to restore it.")
    import subprocess
    for worker_id, worker in core.workers(cfg).items():
        try:
            active = subprocess.run(["systemctl", "--user", "is-active", worker["unit"]],
                                    capture_output=True, text=True, timeout=10).stdout.strip() == "active"
        except (OSError, subprocess.SubprocessError):
            active = False
        if active:
            raise ValueError(f"Stop the workers first (mediaenc stop) — {worker_id} is still running.")
    folder = Path(cfg["backup"]["folder"]).expanduser()
    safety = _make_archive(folder / f"macenc-prerestore-{time.strftime('%Y%m%d-%H%M%S')}.tar.gz", cfg)
    with tempfile.TemporaryDirectory() as scratch:
        with tarfile.open(path, "r:gz") as archive:
            archive.extractall(scratch, filter="data")
        extracted = Path(scratch)
        for entry in FILES:                     # config, login, keys, lists, path map
            source = extracted / entry
            if source.is_file():
                target = core.DATA / entry
                target.parent.mkdir(parents=True, exist_ok=True)
                if entry == "config.json" or entry.startswith("keys/") or entry == "web/auth.json":
                    target.write_bytes(source.read_bytes())
                    os.chmod(target, 0o600)
                else:
                    source.replace(target)
        # Database last, through SQLite's backup API so the live file stays valid.
        with sqlite3.connect(str(extracted / "macenc.db"), timeout=30) as source, \
                sqlite3.connect(str(core.DB_FILE), timeout=30) as target:
            source.backup(target)
        for suffix in ("-wal", "-shm"):         # drop stale side files from the old database
            Path(str(core.DB_FILE) + suffix).unlink(missing_ok=True)
    core.log_line(f"Restored backup {name} (safety copy: {safety.name})")
    return f"Restored {name}. Safety copy of the previous state: {safety.name}. Restart the dashboard to use it."



if __name__ == "__main__":
    if sys.argv[1:] == ["now"]:
        print(backup_now())
    elif sys.argv[1:] == ["verify"]:
        import json
        print(json.dumps(verify_latest(), indent=1))
    else:
        print(__doc__)
