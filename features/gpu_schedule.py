"""Quiet hours for the GPUs (1.32.0): pause chosen GPUs during set hours, for example while you game or sleep.

The heat guard (macenc_guard.py, every 15 s in the dashboard) asks the "hold_worker" hook why a GPU should be
paused. During quiet hours this feature answers, so the guard freezes that GPU's encode in place (like
`mediaenc pause`) and continues it when the quiet hours end. Nothing is lost; a file just takes longer.

Settings → GPUs & machines → Quiet hours. "gpus" is a comma-separated list of worker ids (the Settings
card shows a tick box per GPU instead); empty means every GPU. Hours work across midnight (22 → 7).
The GPU temperature limit stays in GPU temperature (the heat guard itself).
"""
import time

from macenc_features import Feature

DAYS = {"every": "Every day", "weekdays": "Monday to Friday", "weekends": "Saturday and Sunday"}


def in_hours(hour, start, end):
    """Is this hour inside start..end (end not included)? Works across midnight."""
    if start == end:
        return False                               # from 8 to 8: no quiet hours
    return start <= hour < end if start < end else hour >= start or hour < end


def is_quiet_now(settings, now=None):
    now = time.localtime(now)
    start, end = int(settings.get("start", 17)), int(settings.get("end", 23))
    days = settings.get("days", "every")
    # past midnight, the quiet hours belong to the day they started on
    started_day = now.tm_wday if not (start > end and now.tm_hour < end) else (now.tm_wday - 1) % 7
    if days == "weekdays" and started_day >= 5:
        return False
    if days == "weekends" and started_day < 5:
        return False
    return in_hours(now.tm_hour, start, end)


def chosen_gpus(settings):
    return {name.strip() for name in str(settings.get("gpus") or "").split(",") if name.strip()}


def hold_worker(worker_id, cfg):
    settings = cfg["gpu_schedule"]
    if not settings.get("enabled") or not is_quiet_now(settings):
        return None
    gpus = chosen_gpus(settings)
    if gpus and worker_id not in gpus:
        return None
    return f"quiet hours until {int(settings.get('end', 23)):02d}:00"


def validate(section, cfg):
    import macenc_core as core
    known = set(core.workers(cfg))
    unknown = chosen_gpus(section) - known
    if unknown:
        raise ValueError(f"Quiet hours: unknown GPU {', '.join(sorted(unknown))}.")
    section["gpus"] = ",".join(sorted(chosen_gpus(section)))


def api_now(query):
    """GET /api/gpu-schedule → which GPUs are in quiet hours right now (for the dashboard)."""
    import macenc_core as core
    cfg = core.load_config()
    return {"quiet": {worker_id: hold_worker(worker_id, cfg) for worker_id in core.workers(cfg)},
            "workers": {worker_id: core.worker_label(worker_id, cfg) for worker_id in core.workers(cfg)}}


FEATURE = Feature(
    name="gpu_schedule", title="Quiet hours",
    description=("Pause GPUs during set hours, for example while you play games or watch on the same PC. The encode "
                 "is frozen in place and continues by itself when the quiet hours end. The temperature limit is in "
                 "GPU temperature above."),
    settings="gpu_schedule", defaults={"enabled": False, "start": 17, "end": 23, "days": "every", "gpus": ""},
    fields=[
        {"key": "enabled", "type": "bool", "switch": True, "label": "Quiet hours",
         "on": "On: the GPUs below pause during these hours (after the file they're on).",
         "off": "Off: the GPUs encode at any time."}, 
        {"key": "start", "type": "int", "label": "From (hour, 0–23)", "min": 0, "max": 23},
        {"key": "end", "type": "int", "label": "Until (hour, 0–23)", "min": 0, "max": 23,
         "help": "Across midnight works too: 22 to 7."},
        {"key": "days", "type": "select", "label": "On", "options": [[key, label] for key, label in DAYS.items()]},
        {"key": "gpus", "type": "text", "label": "Which GPUs", "help": "Tick the GPUs to pause. None ticked: all of them."},
    ],
    settings_page="gpus", validate=validate,
    get={"/api/gpu-schedule": api_now},
    hooks={"hold_worker": hold_worker},
)
