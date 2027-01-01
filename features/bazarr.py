"""Bazarr (subtitles), as a feature (moved here in 1.25.0 from macenc_requirements.py, arr_extras.py and macenc_web.py).

After each re-encode, asks Bazarr to look at that movie or show again, so it knows the new file.
Adds: settings card (Integrations), Requirements line with its on/off switch, and the after_encode hook.
"""
import urllib.error, urllib.parse, urllib.request

from macenc_features import Feature

DEFAULT_URL = "http://127.0.0.1:6767"


def status(cfg):
    """Is Bazarr there, and does it accept our API key? "missing", "no key", "bad key" or "ok"."""
    bazarr = cfg.get("bazarr") or {}
    url = (bazarr.get("url") or "").rstrip("/")
    if not url:
        return "missing"
    try:
        urllib.request.urlopen(url, timeout=3)
    except urllib.error.HTTPError:
        pass                                   # it answered (e.g. 401): it's there
    except Exception:
        return "missing"
    if not bazarr.get("api_key"):
        return "no key"
    try:
        urllib.request.urlopen(urllib.request.Request(url + "/api/system/status", headers={"X-API-KEY": bazarr["api_key"]}),
                               timeout=5).read()
        return "ok"
    except Exception:
        return "bad key"


def validate(section, cfg):
    if section.get("enabled") and not section.get("api_key"):
        raise ValueError("Bazarr: paste its API key first (Bazarr → Settings → General).")


def after_encode(path, cfg):
    """Ask Bazarr to look again at the movie/show the new file belongs to: its subtitle files, then its details.
    ("sync" here means with Radarr/Sonarr; it doesn't change subtitle timing. An encode keeps the length.)"""
    bazarr = cfg.get("bazarr") or {}
    if not bazarr.get("enabled") or not bazarr.get("url") or not bazarr.get("api_key"):
        return []
    import arr_extras
    app, item = arr_extras.find_item(path)
    if not item:
        return ["bazarr: this file isn't in Radarr/Sonarr, nothing to tell Bazarr"]
    endpoint, id_name = ("movies", "radarrid") if app == "radarr" else ("series", "seriesid")
    try:
        for action in ("scan-disk", "sync"):
            request = urllib.request.Request(f"{bazarr['url'].rstrip('/')}/api/{endpoint}", method="PATCH",
                                             data=urllib.parse.urlencode({id_name: item["id"], "action": action}).encode(),
                                             headers={"X-API-KEY": bazarr["api_key"]})
            urllib.request.urlopen(request, timeout=30).read()
        return [f"bazarr: subtitles re-checked for {item['title']}"]
    except Exception as error:
        return [f"bazarr: request failed ({error})"]


ADVICE = ("Recommended if you use subtitles. Bazarr downloads missing subtitles for everything in Radarr and Sonarr, "
          "in the languages you choose, and Plex shows them. A re-encode replaces the video file, and subtitles are "
          "matched to the exact file: with this switched on, macenc asks Bazarr to look at each title again right after "
          "its encode, so it knows the new file. Subtitle timing isn't changed.")
STEPS = [
    "Easiest is Docker, next to Radarr and Sonarr (same Docker network if they run in Docker):",
    "docker run -d --name bazarr --restart unless-stopped -p 6767:6767 -e PUID=1000 -e PGID=1000 "
    "-v /path/to/bazarr-config:/config -v /path/to/movies:/movies -v /path/to/tv:/tv lscr.io/linuxserver/bazarr:latest",
    "Mount the movie and TV folders at the same paths Radarr and Sonarr see, so no path mapping is needed.",
    "Open http://this-pc:6767 → Settings → General: turn on a login (Forms). Then Settings → Radarr and Sonarr: "
    "add their address and API key; Settings → Languages: make a language profile; Settings → Providers: add one "
    "or more (OpenSubtitles.com needs a free account).",
    "Copy the API key from Bazarr → Settings → General into macenc Settings → Integrations → Bazarr, then switch it on here.",
]


def requirements(cfg):
    """Bazarr's line on the Requirements page, with its on/off switch and install advice."""
    import macenc_requirements
    bazarr = cfg.get("bazarr") or {}
    found_status, switched_on, url = status(cfg), bool(bazarr.get("enabled")), bazarr.get("url", "")
    if found_status == "missing":
        state = "warn" if switched_on else "optional"
        found = f"not found at {url}" + (" · switched on, but nothing answers" if switched_on else "")
    elif found_status == "no key":
        state, found = "warn", f"found at {url} · paste its API key in Settings → Integrations → Bazarr"
    elif found_status == "bad key":
        state, found = "warn", f"found at {url} · it refused the API key, check Settings → Integrations → Bazarr"
    else:
        state, found = ("ok", f"{url} · connected") if switched_on else ("off", f"{url} · installed, switched off")
    installed = found_status != "missing"
    return [macenc_requirements._item(
        macenc_requirements.OTHER_SOFTWARE, "Bazarr (subtitles)", "Re-checks the subtitles of each re-encoded movie or episode.",
        state, found, toggle={"setting": "bazarr", "on": switched_on, "can_turn_on": found_status == "ok"},
        advice="" if installed else ADVICE, steps=[] if installed else STEPS, link="https://wiki.bazarr.media/")]


def toggle(turn_on):
    """The switch on the Requirements page."""
    import macenc_core as core
    cfg = core.load_config()
    if turn_on:
        found_status = status(cfg)
        if found_status == "missing":
            raise ValueError(f"Bazarr doesn't answer at {cfg['bazarr']['url']}. Install it first (see the steps below), "
                             "or fix its address in Settings → Integrations → Bazarr.")
        if found_status != "ok":
            raise ValueError("Bazarr is there, but macenc needs its API key: paste it in Settings → Integrations → Bazarr.")
    cfg["bazarr"]["enabled"] = bool(turn_on)
    core.save_config(cfg)
    return "Bazarr switched on: subtitles are re-checked after each encode." if turn_on else "Bazarr switched off."


FEATURE = Feature(
    name="bazarr", title="Bazarr",
    description=("Bazarr finds subtitles for Radarr/Sonarr. After a file is replaced, macenc asks it to look at that movie or "
                 "show again, so it knows the new file. Subtitle timing isn't changed. Does nothing until Bazarr "
                 "is installed: the Requirements page checks for it and shows how to install it."),
    settings="bazarr", defaults={"enabled": False, "url": DEFAULT_URL, "api_key": ""},
    fields=[
        {"key": "enabled", "type": "bool", "label": "Ask Bazarr to re-check the subtitles after each re-encode"},
        {"key": "url", "type": "url", "label": "Bazarr address", "placeholder": DEFAULT_URL, "default": DEFAULT_URL},
        {"key": "api_key", "type": "secret", "label": "Bazarr API key", "help": "The key is in Bazarr → Settings → General → Security."},
    ],
    settings_page="integrations", validate=validate,
    hooks={"after_encode": after_encode, "requirements": requirements}, toggle=toggle,
)
