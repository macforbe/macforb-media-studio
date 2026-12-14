"""When macenc asks Plex to analyse new encodes (1.30.0).

After each encode macenc asks Plex to analyse the new file, so it finds intro and credits markers again
(Settings → Integrations → Plex → markers). Plex also measures the audio loudness then, which can take
every CPU core for minutes; with a GPU finishing a TV episode every few minutes that kept the PC busy all day
(2026-12-14). So by default the requests wait for the early morning, and macenc_core.plex_analyze_due() sends
them one at a time, only while Plex has no other analysis running.

Hook "plex_analyze_wait"(cfg) → why to wait (text) or None to go ahead.
"""
import time

from macenc_features import Feature


def in_hours(hour, start, end):
    """Is this hour inside start..end (end not included)? Works across midnight (22 → 6)."""
    if start == end:
        return True
    return start <= hour < end if start < end else hour >= start or hour < end


def plex_analyze_wait(cfg):
    settings = cfg["plex_schedule"]
    if settings.get("when") != "hours":
        return None
    start, end = int(settings.get("start", 2)), int(settings.get("end", 7))
    if in_hours(time.localtime().tm_hour, start, end):
        return None
    return f"waiting for {start:02d}:00–{end:02d}:00"


FEATURE = Feature(
    name="plex_schedule", title="Plex analysis schedule",
    description=("After each encode macenc asks Plex to analyse the new file, so it finds intro and credits markers "
                 "again. Plex measures the audio loudness at the same time, which can keep the processor busy for minutes "
                 "per file. macenc always sends these one at a time, only when Plex isn't already analysing something; "
                 "here you choose when."),
    settings="plex_schedule", defaults={"when": "hours", "start": 2, "end": 7},
    fields=[
        {"key": "when", "type": "select", "label": "Send them",
         "options": [["hours", "Only between the hours below (recommended)"], ["now", "Right after each encode"]]},
        {"key": "start", "type": "int", "label": "From (hour, 0–23)", "min": 0, "max": 23},
        {"key": "end", "type": "int", "label": "Until (hour, 0–23)", "min": 0, "max": 23,
         "help": "Default 2 to 7 in the morning. Files encoded during the day wait until then. To stop these requests "
                 "altogether, turn off markers in the Plex settings above."},
    ],
    settings_page="integrations",
    hooks={"plex_analyze_wait": plex_analyze_wait},
)
