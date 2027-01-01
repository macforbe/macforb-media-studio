"""Key warnings (1.67.0): notices when Plex, Radarr, Sonarr, Lidarr or Bazarr stops accepting macenc's key.

The dashboard asks each connected app every few minutes whether it still accepts the saved key. A problem
shows as a plain message with a button to the right settings, and once in the bell (and its webhook).
Also answers the Test buttons. Keys are only ever sent to their own app and never returned or logged.
"""
import json, sys, threading, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor

from macenc_features import Feature

EVERY = 300            # seconds between checks
OFFLINE_CHECKS = 2     # an app must be missing this often in a row before it's reported (it may be restarting)
GENERAL = "Settings → General"

# card: the title of its settings card. without: what doesn't happen while it's broken.
APPS = {
    "plex": {"name": "Plex", "card": "Plex", "word": "token", "where": "",
             "without": "Plex isn't told about new encodes."},
    "radarr": {"name": "Radarr", "card": "Radarr / Sonarr", "word": "key", "where": GENERAL, "status": "/api/v3/system/status",
               "without": "Radarr isn't told about new encodes, and posters may be missing."},
    "sonarr": {"name": "Sonarr", "card": "Radarr / Sonarr", "word": "key", "where": GENERAL, "status": "/api/v3/system/status",
               "without": "Sonarr isn't told about new encodes, and posters may be missing."},
    "lidarr": {"name": "Lidarr", "card": "Lidarr", "word": "key", "where": GENERAL, "status": "/api/v1/system/status",
               "without": "macenc can't see your artists."},
    "bazarr": {"name": "Bazarr", "card": "Bazarr", "word": "key", "where": GENERAL + " → Security", "status": "/api/system/status",
               "without": "Bazarr isn't told about new encodes."},
}

_lock = threading.Lock()
_last = {"at": 0, "saved": None, "results": {}, "missed": {}}


def saved(app, cfg):
    """(address, key) macenc has for this app."""
    if app in ("radarr", "sonarr"):
        import arr_notify
        return (cfg["arr"][app].get("url") or "").rstrip("/"), arr_notify.api_key(cfg, app) or ""
    section, url, key = {"plex": ("plex", "url", "token"), "lidarr": ("music", "lidarr_url", "api_key"),
                         "bazarr": ("bazarr", "url", "api_key")}[app]
    values = cfg.get(section) or {}
    return (values.get(url) or "").rstrip("/"), values.get(key) or ""


def in_use(cfg):
    """{app: (address, key)} of the apps that are set up and switched on."""
    on = {"plex": cfg["plex"].get("enabled"), "radarr": True, "sonarr": True,
          "lidarr": (cfg.get("music") or {}).get("enabled", True), "bazarr": (cfg.get("bazarr") or {}).get("enabled")}
    found = {app: saved(app, cfg) for app in APPS if on[app]}
    return {app: pair for app, pair in found.items() if all(pair)}


def ask(app, url, key):
    """The app's own name from its status page. Raises when it refuses or doesn't answer."""
    if app == "plex":
        import macenc_core as core
        core.plex_request({"plex": {"url": url, "token": key}}, "/library/sections")
        return "Plex"
    request = urllib.request.Request(url + APPS[app]["status"], headers={"X-Api-Key": key})
    with urllib.request.urlopen(request, timeout=8) as response:
        answer = json.loads(response.read())
    if app == "bazarr":
        return "Bazarr" if "bazarr_version" in answer["data"] else "another app"
    return answer.get("appName") or APPS[app]["name"]


def check(app, url, key, cfg):
    """{"app", "state", "title", "text"}. state: ok, key (refused), address (another app answers) or offline."""
    info = APPS[app]
    name, word = info["name"], info["word"]

    def result(state, title, text=""):
        return {"app": app, "name": name, "state": state, "title": title, "text": text, "card": info["card"]}

    not_app = result("address", f"{name}'s address isn't right", f"Something answers at {url}, but it isn't {name}. Check the address.")
    try:
        answered = ask(app, url, key)
    except urllib.error.HTTPError as error:
        if error.code in (401, 403):
            owner = next((APPS[other]["name"] for other in APPS if other != app and saved(other, cfg)[1] == key), None)
            fix = (f"Copy the key from {name} → {info['where']} and paste it here." if info["where"]
                   else "Sign in with Plex again to get a new one.")
            return result("key", f"{name} isn't accepting macenc's {word}", (f"That's {owner}'s key. " if owner else "") + fix)
        if error.code == 404:
            return not_app
        return result("offline", f"{name} has a problem", f"It answered with error {error.code}.")
    except (ValueError, KeyError, TypeError, AttributeError):       # not the answer this app gives
        return not_app
    except Exception:
        return result("offline", f"macenc can't reach {name}", f"Nothing answers at {url}. Is {name} running?")
    if answered != name:
        return result("address", f"{name}'s address isn't right", f"{answered} answers at {url}. Check the address.")
    return result("ok", f"{name} is connected")


def results(force=False):
    """Every app in use, checked now if the last check is old or its settings changed since."""
    import macenc_core as core
    with _lock:
        cfg = core.load_config()
        apps = in_use(cfg)
        changed = {app for app in apps if (_last["saved"] or {}).get(app) != apps[app]}
        due = force or time.time() - _last["at"] >= EVERY - 5
        todo = list(apps) if due else [app for app in apps if app in changed]
        kept = {app: found for app, found in _last["results"].items() if app in apps}
        if todo:
            with ThreadPoolExecutor(len(todo)) as pool:
                for found in pool.map(lambda app: check(app, *apps[app], cfg), todo):
                    app = found["app"]
                    missed = _last["missed"].get(app, 0) + 1 if found["state"] == "offline" and app not in changed else int(found["state"] == "offline")
                    _last["missed"][app] = missed
                    # its first missed answer may only be a restart: not a problem yet
                    found["problem"] = found["state"] in ("key", "address") or missed >= OFFLINE_CHECKS
                    kept[app] = found
        _last.update(saved=apps, results=kept)
        if due:
            _last["at"] = time.time()
        if todo or set(told()) - set(apps):
            tell(kept, cfg)
        return [kept[app] for app in APPS if app in kept]


def told_file():
    import macenc_core as core
    return core.STATE / "connections.json"


def told():
    """{app: state} of the problems already sent to the bell, so a dashboard restart doesn't repeat them."""
    try:
        found = json.loads(told_file().read_text())
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError):
        return {}


def tell(found, cfg):
    """One line in the bell when a connection breaks, and one when it works again."""
    events = sys.modules.get("macenc_feature_events")
    before, now, new = told(), {}, []
    for app, item in found.items():
        if item["problem"]:
            now[app] = item["state"]
            if before.get(app) != item["state"] and events:
                new.append(events.event("connection", "problems", "warn", item["title"],
                                        f"{item['text']} Encoding carries on. {APPS[app]['without']}"))
        elif app in before:
            if item["state"] == "ok":
                if events:
                    new.append(events.event("connection", "problems", "good", f"{item['name']} is connected again"))
            else:
                now[app] = before[app]
    if now != before:
        told_file().parent.mkdir(parents=True, exist_ok=True)
        told_file().write_text(json.dumps(now))
    if new:
        events.add_events(new, cfg)


def api_connections(query):
    """GET /api/connections → the apps in use; problem: true for the ones to show."""
    return {"items": [dict(item, without=APPS[item["app"]]["without"]) for item in results()]}


def api_check(body):
    """POST /api/connections/check → the same, asked again now."""
    results(force=True)
    return api_connections({})


def api_test(body):
    """POST /api/connections/test {app, url, key} → test what's typed in; an empty box uses what's saved."""
    import macenc_core as core
    app = body.get("app")
    if app not in APPS:
        raise ValueError("Unknown app.")
    cfg = core.load_config()
    url, key = saved(app, cfg)
    url, key = (body.get("url") or "").strip().rstrip("/") or url, (body.get("key") or "").strip() or key
    if not url or not key:
        raise ValueError(f"Enter {APPS[app]['name']}'s address and {APPS[app]['word']} first.")
    if not url.startswith(("http://", "https://")):
        raise ValueError("The address must start with http:// or https://")
    found = check(app, url, key, cfg)
    return {"ok": found["state"] == "ok", "message": f"{found['title']}. {found['text']}".strip()}


def api_arr_test(body):
    """POST /api/arr/test → the Test button of the Radarr / Sonarr card (it saves the card first)."""
    import macenc_core as core
    cfg, lines = core.load_config(), []
    for app in ("radarr", "sonarr"):
        url, key = saved(app, cfg)
        found = check(app, url, key, cfg) if url and key else {"title": f"{APPS[app]['name']} isn't set up", "text": ""}
        lines.append(f"{found['title']}. {found['text']}".strip())
    return {"message": " ".join(lines)}


FEATURE = Feature(
    name="connections", title="Connections",
    description="Warns you when an app macenc talks to stops accepting its key.",
    get={"/api/connections": api_connections},
    post={"/api/connections/check": api_check, "/api/connections/test": api_test, "/api/arr/test": api_arr_test},
    jobs=[{"name": "check", "every": EVERY, "run": results}],
)
