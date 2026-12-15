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


def backup_now(cfg=None):
    """Write one backup and remove the oldest beyond the number to keep. Returns a message."""
    cfg = cfg or core.load_config()
    folder = Path(cfg["backup"]["folder"]).expanduser()
    folder.mkdir(parents=True, exist_ok=True)
    os.chmod(folder, 0o700)
    target = folder / f"macenc-backup-{time.strftime('%Y-%m-%d')}.tar.gz"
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


if __name__ == "__main__":
    if sys.argv[1:] == ["now"]:
        print(backup_now())
    else:
        print(__doc__)
