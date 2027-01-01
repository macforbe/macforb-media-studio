"""Notifications (1.32.0): a bell in the top bar with what happened, webhooks, and an installable app.

Every 30 s the dashboard reads the new lines of encode.log and turns the important ones into events:
an encode finished, a file failed, a GPU error, a GPU too hot, a machine offline, a low quality score.
It also notices when every running GPU sits idle while files are waiting (like the stuck claim of
2026-12-14). The newest 500 events are kept in DATA/events.jsonl.

  - the bell shows them, with a red count of the ones you haven't seen (web/features/events.js)
  - the open dashboard can show them as desktop/phone notifications too (your browser asks first)
  - a webhook gets the kinds you choose: Discord, ntfy (phone push with the ntfy app), or any address
    that takes JSON, like Home Assistant (https://<home assistant>/api/webhook/<id>)
  - /manifest.webmanifest makes the dashboard installable as an app (Chrome/Edge: Install; iPhone: Add to Home Screen)
"""
import json, os, re, threading, time, urllib.request, uuid

from macenc_features import Feature, Raw

KEEP = 500
STUCK_MINUTES = 10
LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) \[([^\]]+)\] (.*)$")
_lock = threading.Lock()
_watch = {"current": {}, "idle_since": None, "stuck_sent": False}


def events_file():
    import macenc_core as core
    return core.DATA / "events.jsonl"


def offset_file():
    import macenc_core as core
    return core.STATE / "events-offset"


def read_events():
    try:
        lines = events_file().read_text(errors="replace").splitlines()
    except OSError:
        return []
    events = []
    for line in lines:
        try:
            events.append(json.loads(line))
        except ValueError:
            pass
    return events


def add_events(new_events, cfg):
    if not new_events:
        return
    with _lock:
        events = (read_events() + new_events)[-KEEP:]
        temp_path = events_file().with_suffix(".tmp")
        temp_path.write_text("".join(json.dumps(event) + "\n" for event in events))
        temp_path.replace(events_file())
    settings = cfg["events"]
    for event in new_events:
        if settings.get("webhook") and settings.get("send_" + event["group"], False):
            try:
                send_webhook(settings["webhook"], event)
            except Exception as error:
                import macenc_core as core
                core.log_line(f"notifications: webhook failed ({type(error).__name__}: {error})"[:300])


def send_webhook(url, event):
    """Discord ({"content"}), ntfy (text + Title header) or plain JSON (Home Assistant and others)."""
    title, text = event["title"], event.get("text") or ""
    headers = {"User-Agent": "macenc", "Content-Type": "application/json"}
    if "discord.com/api/webhooks/" in url or "discordapp.com/api/webhooks/" in url:
        data = json.dumps({"content": f"**{title}**" + (f"\n{text}" if text else "")})
    elif "ntfy" in url:
        data = text or title
        headers = {"User-Agent": "macenc", "Title": title.encode("utf-8").decode("latin-1", "ignore"),
                   "Priority": "high" if event["level"] == "bad" else "default"}
    else:
        data = json.dumps({key: event[key] for key in ("kind", "level", "title", "text", "file", "worker", "at") if key in event})
    urllib.request.urlopen(urllib.request.Request(url, data=data.encode(), headers=headers), timeout=15).read()


def event(kind, group, level, title, text="", worker="", file="", at=None):
    return {"id": uuid.uuid4().hex[:12], "at": at or time.time(), "kind": kind, "group": group, "level": level,
            "title": title, "text": text, "worker": worker, "file": file}


def worker_name(worker_id, cfg):
    import macenc_core as core
    return core.worker_label(worker_id, cfg) if worker_id in core.workers(cfg) else worker_id


def from_line(line, cfg):
    """An event for one encode.log line, or None."""
    match = LINE.match(line)
    if not match:
        return None
    stamp, worker_id, message = match.groups()
    at = time.mktime(time.strptime(stamp, "%Y-%m-%d %H:%M:%S"))
    current = _watch["current"]
    if message.startswith("ENCODE ") and "/" in message:
        current[worker_id] = message[message.index("/"):]
        return None
    file = current.get(worker_id, "")
    name = os.path.splitext(os.path.basename(file))[0] if file else ""
    who = worker_name(worker_id, cfg)
    if message.startswith("DONE "):
        return event("done", "done", "good", f"Encoded: {name or 'a file'}", f"{message[5:]} · {who}", worker_id, file, at)
    if message.startswith("FAIL") or message.startswith("!!!"):
        return event("failed", "problems", "bad", f"Failed: {name or 'a file'}", f"{message} · {who}", worker_id, file, at)
    if message.startswith("GPU ERROR"):
        return event("gpu", "problems", "bad", f"{who}: GPU error", message, worker_id, file, at)
    if message.startswith("Stopped. GPU fault"):
        return event("gpu", "problems", "bad", f"{who} stopped after GPU faults", message, worker_id, "", at)
    if "below the minimum" in message:
        return event("quality", "problems", "warn", f"Low quality score: {name}", message, worker_id, file, at)
    if message.startswith("ALERT "):
        return event("heat", "heat", "warn" if "all clear" not in message else "good", message[6:].split(";")[0], "", worker_id, "", at)
    if message.endswith("not reachable – retrying every 5 min"):
        return event("offline", "problems", "warn", message.split(" not reachable")[0] + " is offline", "macenc retries every 5 minutes.", worker_id, "", at)
    if message.startswith("Original restored"):
        return event("restored", "done", "info", message, "", worker_id, "", at)
    if message.startswith("Cleared an empty claim"):
        return event("fixed", "problems", "info", "Fixed a stuck claim", message, worker_id, "", at)
    return None


def read_new_lines():
    """encode.log lines added since the last look (from the end on the very first run)."""
    import macenc_core as core
    try:
        size = core.LOG.stat().st_size
    except OSError:
        return []
    try:
        offset = int(offset_file().read_text())
    except (OSError, ValueError):
        offset = max(0, size - 20000)                 # first run: only the last few lines, for context
    if offset > size:
        offset = 0                                    # the log was rotated
    with open(core.LOG, "rb") as log:
        log.seek(offset)
        data = log.read(4_000_000)
    end = data.rfind(b"\n") + 1                       # only whole lines; the rest next time
    offset_file().parent.mkdir(parents=True, exist_ok=True)
    offset_file().write_text(str(offset + end))
    return data[:end].decode("utf-8", "replace").splitlines()


def watch():
    """Job, every 30 s: new log lines → events; and the "GPUs idle while files wait" check."""
    import macenc_core as core, macenc_features
    cfg = core.load_config()
    new_events = [found for found in (from_line(line, cfg) for line in read_new_lines()) if found]
    status = macenc_features.service("status")
    if status:
        running = [worker for worker in status.get("workers", []) if worker.get("state") != "stopped"]
        waiting = status.get("backlog_count", 0) + len(status.get("queue", []))
        all_idle = running and all(worker.get("state") == "idle" for worker in running)
        if all_idle and waiting and not core.trial():     # (Try it first waits for an answer on purpose)
            _watch["idle_since"] = _watch["idle_since"] or time.time()
            if time.time() - _watch["idle_since"] > STUCK_MINUTES * 60 and not _watch["stuck_sent"]:
                _watch["stuck_sent"] = True
                new_events.append(event("stuck", "problems", "bad", "GPUs idle while files are waiting",
                                        f"Every running GPU has been idle for {STUCK_MINUTES} minutes, but {waiting} files are waiting. "
                                        "Check the log, or run: mediaenc doctor"))
        else:
            _watch.update(idle_since=None, stuck_sent=False)
    add_events(new_events, cfg)


def api_events(query):
    """GET /api/events → the newest events first (at most 100)."""
    return {"items": list(reversed(read_events()))[:100]}


def api_test(body):
    """POST /api/events/test → send a test event (to the bell and the webhook)."""
    import macenc_core as core
    cfg = core.load_config()
    test = event("test", "problems", "info", "Test notification from macenc", "If you see this, notifications work.")
    with _lock:
        events = (read_events() + [test])[-KEEP:]
        events_file().write_text("".join(json.dumps(item) + "\n" for item in events))
    if not cfg["events"].get("webhook"):
        return {"message": "Added to the bell. No webhook is set, so nothing was sent."}
    try:
        send_webhook(cfg["events"]["webhook"], test)
    except Exception as error:
        raise ValueError(f"The webhook didn't take it: {error}")
    return {"message": "Sent. Check the bell and your webhook."}


def manifest(query, logged_in, headers):
    """/manifest.webmanifest: lets browsers install the dashboard as an app. Public (it says nothing private)."""
    import macenc_core as core
    owner = core.load_config()["about"].get("owner") or ""
    data = {"name": "macenc" + (f" – {owner}" if owner else ""), "short_name": "macenc", "start_url": "/", "scope": "/",
            "display": "standalone", "background_color": "#000000", "theme_color": "#08090c",
            "description": "GPU re-encoder for your Plex library",
            "icons": [{"src": "/brand/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
                      {"src": "/brand/icon-180.png", "sizes": "180x180", "type": "image/png"},
                      {"src": "/brand/favicon.svg", "sizes": "any", "type": "image/svg+xml"}]}
    return 200, Raw(json.dumps(data).encode(), "application/manifest+json", [("Cache-Control", "public, max-age=3600")])


def validate(section, cfg):
    url = section.get("webhook") or ""
    if url and not re.match(r"^https?://", url):
        raise ValueError("Notifications: the webhook address must start with https://")


FEATURE = Feature(
    name="events", title="Notifications",
    description=("The bell in the top bar lists what happened: finished encodes, failures, GPU errors and heat, machines "
                 "going offline, and GPUs idle while files wait. A webhook can get them too: Discord, ntfy (push to your "
                 "phone with the ntfy app) or any address that takes JSON, like Home Assistant."),
    settings="events", defaults={"webhook": "", "send_problems": True, "send_done": False, "send_heat": False},
    fields=[
        {"key": "webhook", "type": "secret", "label": "Webhook address (optional)",
         "help": "Discord: a channel's Integrations → Webhooks → Copy URL. ntfy: https://ntfy.sh/<a topic only you know>. "
                 "Home Assistant: https://<your Home Assistant>/api/webhook/<webhook id>. Kept hidden like a password."},
        {"key": "send_problems", "type": "bool", "label": "Send problems (failures, GPU errors, offline machines, GPUs stuck)"},
        {"key": "send_done", "type": "bool", "label": "Send every finished encode"},
        {"key": "send_heat", "type": "bool", "label": "Send heat pauses (Alerts can send these too)"},
    ],
    settings_page="notify", validate=validate,
    get={"/api/events": api_events}, post={"/api/events/test": api_test},
    public_get={"/manifest.webmanifest": manifest},
    jobs=[{"name": "watch", "every": 30, "run": watch}],
)
