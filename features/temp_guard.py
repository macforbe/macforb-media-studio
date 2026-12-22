"""Disk-aware pause (1.51.0): don't start an encode when the temp folder is nearly full.

encode.sh asks `macenc_core.py temp-min-free` before picking a file: below the pause
threshold it idles (checking every 30 s) instead of starting an encode that would run
out of room halfway through. Once the worker has held, it waits for the resume
threshold (pause + margin) so it doesn't flap on and off at the boundary. The file
being encoded is never interrupted — the pause only ever happens between files.

Settings -> GPUs & machines -> Temp space. On by default at 20 GB pause / +10 GB margin,
the same line doctor warns about.
"""
import shutil

import macenc_core as core
from macenc_features import Feature


def api_temp_guard(query):
    """GET /api/temp-guard -> temp folder free space and the thresholds (for the dashboard)."""
    cfg = core.load_config()
    section = cfg.get("temp_guard", {}) or {}
    try:
        pause_at = int(section.get("min_free_gb", 20))
        resume_at = pause_at + int(section.get("resume_margin_gb", 10))
    except (TypeError, ValueError):
        pause_at, resume_at = 20, 30
    try:
        free_gb = shutil.disk_usage(cfg["paths"]["temp"]).free / 1e9
    except OSError:
        free_gb = None
    return {"enabled": bool(section.get("enabled", True)), "pause_gb": pause_at, "resume_gb": resume_at,
            "temp": cfg["paths"]["temp"], "free_gb": round(free_gb, 1) if free_gb is not None else None}


FEATURE = Feature(
    name="temp_guard", title="Temp space",
    description="Pause starting new encodes when the temp folder runs low, and resume automatically "
                "once enough space is free again. A file already encoding is never interrupted.",
    settings="temp_guard", defaults={"enabled": True, "min_free_gb": 20, "resume_margin_gb": 10},
    fields=[
        {"key": "enabled", "type": "bool", "switch": True, "label": "Pause when the temp folder runs low",
         "on": "On: workers idle instead of starting an encode when free space drops below the pause level.",
         "off": "Off: workers start encodes whatever the free space is."},
        {"key": "min_free_gb", "type": "int", "min": 1, "max": 200, "label": "Pause below (GB free)",
         "help": "Free space in the temp folder below which no new encode starts."},
        {"key": "resume_margin_gb", "type": "int", "min": 0, "max": 100, "label": "Resume margin (GB)",
         "help": "Once paused, wait until free space is pause level + this margin, so it doesn't flap."},
    ],
    settings_page="gpus",
    get={"/api/temp-guard": api_temp_guard},
)
