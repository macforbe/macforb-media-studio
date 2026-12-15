"""API access for other apps (1.32.0): read macenc's status with a token, for Home Assistant, Homepage,
Uptime Kuma, scripts and so on.

Make a token in Settings → General → API access (24 characters or more), then ask with the header
  Authorization: Bearer <token>        (or X-Macenc-Token: <token>)
  GET /api/v1/status   GPUs (what each is doing, progress), queue and backlog counts, space saved
  GET /api/v1/stats    the Stats page's numbers (features/stats.py)
  GET /api/v1/events   the newest notifications (features/events.py)
Read-only: a token can't change anything. The token is only accepted in a header, never in the address
(addresses end up in logs). Without a valid token the answer is 401.
"""
import hmac

from macenc_features import Feature


def token_ok(headers):
    import macenc_core as core
    saved = core.load_config()["api_access"].get("token") or ""
    given = (headers.get("Authorization") or "")
    given = given[7:].strip() if given.lower().startswith("bearer ") else (headers.get("X-Macenc-Token") or "").strip()
    return len(saved) >= 24 and bool(given) and hmac.compare_digest(saved.encode(), given.encode())


def guarded(function):
    """A public route that answers only with a valid token (or to a logged-in browser)."""
    def route(query, logged_in, headers):
        if not (logged_in or token_ok(headers)):
            return 401, {"error": "A valid API token is needed (Settings → General → API access)."}
        return 200, function(query)
    return route


def status(query):
    import macenc_core as core, macenc_features
    full = macenc_features.service("status") or {}
    workers = []
    for worker in full.get("workers", []):
        current = worker.get("current") or {}
        workers.append({"id": worker.get("name"), "label": worker.get("card"), "state": worker.get("state"),
                        "file": current.get("name"), "percent": current.get("percent"), "eta_seconds": current.get("eta"),
                        "speed": current.get("speed"), "held": worker.get("held")})
    done = core.read_done()
    return {"version": core.VERSION, "workers": workers, "queue": len(full.get("queue", [])),
            "backlog": full.get("backlog_count"), "encoded": len(done),
            "saved_bytes": sum(before - after for before, after in done.values())}


def stats(query):
    import macenc_features
    module = macenc_features.all_features().get("stats")
    return module.get["/api/stats"](query) if module else {"error": "The Stats feature isn't installed."}


def events(query):
    import macenc_features
    module = macenc_features.all_features().get("events")
    return module.get["/api/events"](query) if module else {"error": "The Notifications feature isn't installed."}


def validate(section, cfg):
    token = section.get("token") or ""
    if token and len(token) < 24:
        raise ValueError("API access: make the token at least 24 characters long (a random mix is best).")


FEATURE = Feature(
    name="api_access", title="API access",
    description=("Lets other apps (Home Assistant, Homepage, scripts) read macenc's status with a token. Read-only. "
                 "Send it as the header \"Authorization: Bearer <token>\" to /api/v1/status, /api/v1/stats or /api/v1/events."),
    settings="api_access", defaults={"token": ""},
    fields=[{"key": "token", "type": "secret", "label": "API token",
             "help": "Make one up, 24 characters or more (for example from a password manager). Leave empty to keep the saved one."}],
    settings_page="general", validate=validate,
    public_get={"/api/v1/status": guarded(status), "/api/v1/stats": guarded(stats), "/api/v1/events": guarded(events)},
)
