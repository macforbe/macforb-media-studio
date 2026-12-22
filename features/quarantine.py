"""Failure quarantine (1.49.0): retry a failing file a few times, then set it aside.

The counting lives in macenc_core.record_failure (called by encode.sh's note_failure);
this feature adds the Settings card (Encoding -> Quarantine) and the Quarantine tab,
which lists every file that failed and lets a person queue it again by hand. With
"delete and ask for a new download" on, macenc_core.quarantine_arr_action deletes a
quarantined Radarr movie or Sonarr episode and asks the *arr to monitor and search
again (off by default; music/Lidarr files are quarantined only).
"""
import macenc_core as core
from macenc_features import Feature


def api_quarantine(query):
    """GET /api/quarantine -> {items: [...], max_attempts: n, delete_and_redownload: bool}."""
    cfg = core.load_config()
    section = cfg.get("quarantine", {}) or {}
    return {"items": core.quarantined_list(), "max_attempts": core.quarantine_max_attempts(cfg),
            "delete_and_redownload": bool(section.get("delete_and_redownload"))}


def retry_quarantined(body):
    """POST /api/quarantine/retry {path} -> forget the failures and queue the file again."""
    path = (body or {}).get("path") or ""
    try:
        core.requeue_quarantined(path)
    except ValueError as error:
        raise ValueError(str(error))
    core.audit("quarantine retry", path)
    return {"message": f"Queued again: {path.rsplit('/', 1)[-1]}"}


FEATURE = Feature(
    name="quarantine", title="Quarantine",
    description="Files that keep failing to encode are retried, then set aside instead of failing forever. "
                "With delete-and-redownload on, a quarantined movie or episode is deleted and Radarr/Sonarr "
                "are asked to monitor and search for a fresh download. Off by default.",
    settings="quarantine", defaults={"max_attempts": 3, "delete_and_redownload": False},
    fields=[
        {"key": "max_attempts", "type": "int", "min": 1, "max": 10, "label": "Retries before quarantining",
         "help": "A file that fails this many times is quarantined instead of being retried again and again."},
        {"key": "delete_and_redownload", "type": "bool", "switch": True, "label": "Delete quarantined files and ask for a new download",
         "on": "On: when a file is quarantined, macenc deletes it (Radarr: the whole movie; Sonarr: that one episode) and asks the *arr to monitor and search again. Music files are kept.",
         "off": "Off: quarantined files are kept exactly where they are, listed in the Quarantine tab."},
    ],
    settings_page="encoding",
    get={"/api/quarantine": api_quarantine},
    post={"/api/quarantine/retry": retry_quarantined},
    tab={"label": "Quarantine", "after": "dash"},
)
