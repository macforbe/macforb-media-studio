"""Health check (1.26.0): /api/health for Uptime Kuma, Home Assistant or a Docker health check.

Built on the same checks as `mediaenc doctor` (macenc_doctor.py). The dashboard can be public (through a
tunnel), so without a login it only says {"status": "ok|warn|fail", "version"}. A logged-in browser, or a
request with the health token from Settings (?token=… or the header X-Macenc-Health-Token), also gets
every check with its fix. The answer is 200 for ok and warn, 503 for fail, so a monitor alerts by itself.
The checks run at most once a minute; other requests get that result.
"""
import hmac, threading, time

from macenc_features import Feature

CACHE_SECONDS = 60
_cache = {"at": 0, "items": None}
_lock = threading.Lock()


def current_checks():
    import macenc_doctor
    with _lock:                                   # one run at a time; the checks take a few seconds
        if _cache["items"] is None or time.time() - _cache["at"] > CACHE_SECONDS:
            _cache.update(items=macenc_doctor.checks(), at=time.time())
        return _cache["items"], _cache["at"]


def token_ok(query, headers):
    import macenc_core as core
    saved = core.load_config()["health"].get("token") or ""
    given = (query.get("token") or [""])[0] or (headers.get("X-Macenc-Health-Token") or "")
    return bool(saved) and bool(given) and hmac.compare_digest(saved.encode(), given.encode())


def api_health(query, logged_in, headers):
    import macenc_core as core, macenc_doctor
    items, checked_at = current_checks()
    status = macenc_doctor.overall(items)
    answer = {"status": status, "version": core.VERSION}
    if logged_in or token_ok(query, headers):
        answer.update(checked=checked_at, data_folder=str(core.DATA), checks=items,
                      problems=[f"{item['name']}: {item['detail']}" for item in items if item["state"] != "ok"])
    return (503 if status == "fail" else 200), answer


def validate(section, cfg):
    token = section.get("token") or ""
    if token and len(token) < 16:
        raise ValueError("Health check: make the token at least 16 characters long (a random mix is best).")


FEATURE = Feature(
    name="health", title="Health check",
    description=("Address for Uptime Kuma, Home Assistant or a Docker health check: /api/health on this dashboard. "
                 "It answers ok, warn or fail (HTTP 503 on fail), from the same checks as the command `mediaenc doctor`. "
                 "Without a login it shows only that word; add ?token=<your token> to get every check and its fix."),
    settings="health", defaults={"token": ""},
    fields=[{"key": "token", "type": "secret", "label": "Health token (optional)",
             "help": "Make one up, 16 characters or more. Then use /api/health?token=… in your monitor. Leave empty to keep the saved one."}],
    settings_page="general", validate=validate,
    public_get={"/api/health": api_health},
)
