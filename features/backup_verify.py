"""Backup verify & restore (1.50.0), as a feature.

The nightly backup itself lives in macenc_backup.py (Settings -> General -> Backup).
This feature adds: a Backups tab listing the backups, a verify check (database
integrity, config/auth JSON, safe extraction), and restore from the dashboard.
Restore verifies first, saves a pre-restore safety copy, refuses while a worker
runs, and restarts the dashboard when it finishes. macenc_doctor checks the
latest backup too (backup_checks).
"""
import subprocess
import threading

import macenc_backup as backup
import macenc_core as core
from macenc_features import Feature


def api_backups(query):
    """GET /api/backups -> {items: [...], latest: verify result for the newest}."""
    return {"items": backup.backups(), "latest": backup.verify_latest()}


def api_verify(query):
    """GET /api/backup/verify[?name=...] -> verify result for one backup (newest by default)."""
    name = (query.get("name") or [None])[0]
    if not name:
        return backup.verify_latest()
    cfg = core.load_config()
    path = backup._backup_path(name, cfg)          # raises ValueError for bad names
    return backup.verify_backup(path)


def restore_backup(body):
    """POST /api/backup/restore {name, confirm: "RESTORE"} -> restore, then restart the dashboard."""
    if (body or {}).get("confirm") != "RESTORE":
        raise ValueError("Type RESTORE to confirm: this replaces your current settings and database.")
    message = backup.restore_backup(body.get("name") or "")
    core.audit("backup restored", body.get("name") or "")
    try:
        if subprocess.run(["systemctl", "--user", "is-active", "macenc-web.service"],
                          capture_output=True, text=True, timeout=10).stdout.strip() == "active":
            threading.Timer(1.0, lambda: subprocess.run(
                ["systemctl", "--user", "restart", "macenc-web.service"],
                capture_output=True, timeout=30)).start()
            message += " Dashboard restarting…"
    except (OSError, subprocess.SubprocessError):
        pass
    return {"message": message}


FEATURE = Feature(
    name="backup_verify", title="Backups",
    description="Verify your backups and restore one from the dashboard. Backups are made nightly "
                "in Settings → General → Backup; restoring replaces settings, login and the database, "
                "after a safety copy of the current state.",
    get={"/api/backups": api_backups, "/api/backup/verify": api_verify},
    post={"/api/backup/restore": restore_backup},
    tab={"label": "Backups", "after": "dash"},
)
