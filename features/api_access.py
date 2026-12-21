"""API access for other apps (1.32.0): read macenc's status with a token, for Home Assistant, Homepage,
Uptime Kuma, scripts and so on.

Make a token in Settings → General → API access: "Generate token" gives one per app (1.48.0), each
with its own name and an expiry date, shaped macenc-<32 letters and digits>. It is shown once; macenc
keeps only its SHA-256 hash, so the list shows it as macenc-****…ab12 and nobody can read it back. Delete
a token to cut that app off. (A token typed in by hand before 1.48.0 still works until you delete it.)
Then ask with the header
  Authorization: Bearer <token>        (or X-Macenc-Token: <token>)
  GET /api/v1/status   GPUs (what each is doing, progress), queue and backlog counts, space saved
  GET /api/v1/stats    the Stats page's numbers (features/stats.py)
  GET /api/v1/events   the newest notifications (features/events.py)
Read-only: a token can't change anything. The token is only accepted in a header, never in the address
(addresses end up in logs). Without a valid token the answer is 401.
"""
import hashlib, hmac, json, os, secrets, string, threading, time

from macenc_features import Feature

PREFIX = "macenc-"
TOKEN_CHARACTERS = string.ascii_letters + string.digits
TOKEN_LENGTH = 32                       # after the prefix: 32 × log2(62) ≈ 190 bits
EXPIRY_CHOICES = {"never": None, "30": 30, "90": 90, "365": 365}
_used_lock = threading.Lock()


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _used_file():
    import macenc_core as core
    return core.STATE / "api-tokens-used.json"


def _last_used():
    try:
        return json.loads(_used_file().read_text())
    except (OSError, ValueError):
        return {}


def _mark_used(token_id):
    """Remember when a token was last used (kept apart from config.json, written at most once a minute)."""
    with _used_lock:
        used = _last_used()
        if time.time() - float(used.get(token_id) or 0) < 60:
            return
        used[token_id] = time.time()
        target = _used_file()
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f".{target.name}.{os.getpid()}.tmp")
        temporary.write_text(json.dumps(used))
        os.replace(temporary, target)


def given_token(headers):
    given = (headers.get("Authorization") or "")
    return given[7:].strip() if given.lower().startswith("bearer ") else (headers.get("X-Macenc-Token") or "").strip()


def token_ok(headers):
    """True when the request carries a token that is saved and hasn't expired."""
    import macenc_core as core
    given = given_token(headers)
    if not given:
        return False
    section = core.load_config()["api_access"]
    given_hash, now, found = _hash(given), time.time(), None
    for token in section.get("tokens") or []:
        # compare every one (constant time each), so the answer takes as long whichever matched
        if hmac.compare_digest(str(token.get("hash") or ""), given_hash) and not (token.get("expires") and token["expires"] < now):
            found = token["id"]
    legacy = section.get("token") or ""
    if not found and len(legacy) >= 24 and hmac.compare_digest(legacy.encode(), given.encode()):
        found = "legacy"
    if found:
        _mark_used(found)
    return bool(found)


def masked(start, end):
    return f"{start}{'*' * 24}{end}"


def list_tokens(query=None):
    """GET /api/api-tokens → the tokens without their secret: name, masked, created, expires, last used."""
    import macenc_core as core
    section = core.load_config()["api_access"]
    used, now = _last_used(), time.time()
    tokens = [{"id": t["id"], "name": t.get("name") or "", "masked": masked(PREFIX, t.get("end") or ""),
               "created": t.get("created"), "expires": t.get("expires"), "last_used": used.get(t["id"]),
               "expired": bool(t.get("expires") and t["expires"] < now)} for t in section.get("tokens") or []]
    legacy = section.get("token") or ""
    if legacy:
        tokens.append({"id": "legacy", "name": "Token typed in by hand (before 1.48.0)", "masked": masked("", legacy[-4:]),
                       "created": None, "expires": None, "last_used": used.get("legacy"), "expired": False})
    return {"tokens": tokens, "prefix": PREFIX}


def create_token(body):
    """POST /api/api-tokens/create {name, expires: never|30|90|365|YYYY-MM-DD} → the new token, shown this once."""
    import macenc_core as core
    import datetime as dt
    name = " ".join(str(body.get("name") or "").split())[:60]
    if not name:
        raise ValueError("Give the token a name, like the app that will use it (Home Assistant, Uptime Kuma…).")
    choice, now = str(body.get("expires") or "never"), time.time()
    if choice in EXPIRY_CHOICES:
        days = EXPIRY_CHOICES[choice]
        expires = now + days * 86400 if days else None
    else:
        try:
            day = dt.date.fromisoformat(choice)
        except ValueError:
            raise ValueError("Pick when the token stops working: never, 30 days, 90 days, a year, or a date.")
        expires = dt.datetime.combine(day, dt.time(23, 59, 59)).timestamp()
        if expires <= now:
            raise ValueError("Pick a date after today.")
    cfg = core.load_config()
    section = cfg["api_access"]
    tokens = list(section.get("tokens") or [])
    if any(t.get("name", "").lower() == name.lower() for t in tokens):
        raise ValueError(f"There is already a token called \"{name}\". Pick another name, or delete that one first.")
    secret = PREFIX + "".join(secrets.choice(TOKEN_CHARACTERS) for _ in range(TOKEN_LENGTH))
    token = {"id": secrets.token_hex(6), "name": name, "hash": _hash(secret), "end": secret[-4:],
             "created": now, "expires": expires}
    tokens.append(token)
    section["tokens"] = tokens
    core.save_config(cfg)
    core.log_line(f"API token \"{name}\" created" + (f", expires {dt.date.fromtimestamp(expires)}" if expires else ""))
    return {"token": secret, "id": token["id"],
            "message": "Token made. Copy it now: it is shown only this once (macenc keeps only a fingerprint of it)."}


def delete_token(body):
    """POST /api/api-tokens/delete {id} → that token stops working at once."""
    import macenc_core as core
    token_id = str(body.get("id") or "")
    cfg = core.load_config()
    section = cfg["api_access"]
    if token_id == "legacy":
        if not section.get("token"):
            raise ValueError("That token is already gone.")
        section["token"] = ""
        name = "the hand-typed token"
    else:
        tokens = list(section.get("tokens") or [])
        match = next((t for t in tokens if t["id"] == token_id), None)
        if not match:
            raise ValueError("That token is already gone.")
        section["tokens"] = [t for t in tokens if t["id"] != token_id]
        name = f"\"{match.get('name')}\""
    core.save_config(cfg)
    core.log_line(f"API token {name} deleted")
    return {"message": f"Deleted {name}. Apps using it can't read macenc any more."}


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
    for token in section.get("tokens") or []:
        if not isinstance(token, dict) or not token.get("id") or len(str(token.get("hash") or "")) != 64:
            raise ValueError("API access: a saved token is damaged. Delete it and generate a new one.")


FEATURE = Feature(
    name="api_access", title="API access",
    description=("Lets other apps (Home Assistant, Homepage, Uptime Kuma, scripts) read macenc's status with a token. "
                 "Read-only. Send it as the header \"Authorization: Bearer <token>\" to /api/v1/status, /api/v1/stats or /api/v1/events."),
    settings="api_access", defaults={"token": "", "tokens": []},
    # no plain fields: the page draws the token list itself (web/index.html apiTokens, 1.48.0)
    fields=[], custom_card=True,
    settings_page="general", validate=validate,
    get={"/api/api-tokens": list_tokens},
    post={"/api/api-tokens/create": create_token, "/api/api-tokens/delete": delete_token},
    public_get={"/api/v1/status": guarded(status), "/api/v1/stats": guarded(stats), "/api/v1/events": guarded(events)},
)
