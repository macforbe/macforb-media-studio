"""Heat alerts (1.26.0): tell someone when the heat guard pauses a GPU, and again when it's cool.

The heat guard (macenc_guard.py) pauses a GPU at "pause at" (Settings → GPUs & machines → GPU temperature)
and continues it at "resume at". This feature, through the guard's "heat" hook:
  - writes an ALERT line to encode.log every time
  - sends an email with the daily-mail settings (Settings → Notifications), if they're filled in
  - posts to a webhook, if one is set: ntfy (https://ntfy.sh/<topic> or your own server) or a Discord webhook
At most one "too hot" message per GPU per hour (a GPU near the limit can pause and resume often); the
"all clear" is sent only after a "too hot" message went out.
"""
import json, time, urllib.request

from macenc_features import Feature

QUIET_SECONDS = 3600


def webhook(url, title, text):
    """ntfy (plain text + Title header) or Discord ({"content": ...})."""
    if "discord.com/api/webhooks/" in url or "discordapp.com/api/webhooks/" in url:
        request = urllib.request.Request(url, data=json.dumps({"content": f"**{title}**\n{text}"}).encode(),
                                         headers={"Content-Type": "application/json", "User-Agent": "macenc"})
    else:
        request = urllib.request.Request(url, data=text.encode(), headers={"Title": title.encode("utf-8").decode("latin-1", "ignore"),
                                                                           "Tags": "thermometer", "User-Agent": "macenc"})
    urllib.request.urlopen(request, timeout=15).read()


def send(title, text, cfg):
    """Email and webhook; returns what happened, for the log."""
    import macenc_core as core
    settings, results = cfg["alerts"], []
    if settings.get("email", True):
        mail = cfg["mail"]
        if mail.get("host") and mail.get("to"):
            try:
                core.send_mail(f"macenc: {title}", text, cfg)
                results.append("email sent")
            except Exception as error:
                results.append(f"email failed ({error})")
        else:
            results.append("no email (fill in Settings → Notifications to get one)")
    if settings.get("webhook"):
        try:
            webhook(settings["webhook"], title, text)
            results.append("webhook sent")
        except Exception as error:
            results.append(f"webhook failed ({error})")
    return results


def heat(event, worker_id, temperature, cfg):
    import macenc_core as core
    settings = cfg["alerts"]
    if not settings.get("heat", True):
        return []
    worker = core.workers(cfg).get(worker_id, {})
    label = core.worker_label(worker_id, cfg) if worker else worker_id
    marker = core.STATE / worker_id / "heat-alert"          # when the last "too hot" message went out
    degrees = f"{temperature:.0f} °C" if temperature is not None else "unknown temperature"
    heat_settings = cfg["heat"]
    if event == "paused":
        try:
            if time.time() - marker.stat().st_mtime < QUIET_SECONDS:
                return [f"[{worker_id}] ALERT GPU too hot ({degrees}): paused; no new message (one was sent within the hour)"]
        except OSError:
            pass
        title = f"{label} too hot: paused"
        text = (f"{label} reached {degrees} (pause at {heat_settings['pause_at']} °C), so macenc paused its encode. "
                f"It continues by itself at {heat_settings['resume_at']} °C. Nothing is lost.\n\n"
                "If this happens often: check the GPU's fans, dust and airflow.")
        results = send(title, text, cfg)
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(f"{time.time()}\n")
        return [f"[{worker_id}] ALERT GPU too hot ({degrees}): paused; " + "; ".join(results)]
    if event == "resumed" and marker.exists():
        marker.unlink(missing_ok=True)
        results = send(f"{label} cooled down: encoding again", f"{label} is down to {degrees} and encoding again.", cfg)
        return [f"[{worker_id}] ALERT all clear ({degrees}): encoding again; " + "; ".join(results)]
    return []


def validate(section, cfg):
    url = section.get("webhook") or ""
    if url and not url.startswith("https://") and not url.startswith("http://"):
        raise ValueError("Alerts: the webhook address must start with https://")


FEATURE = Feature(
    name="alerts", title="Alerts",
    description=("When the heat guard pauses a GPU, macenc writes it in the log and tells you: by email (with the "
                 "Notifications settings) and/or a webhook. At most one message per GPU per hour, and an \"all clear\" "
                 "when it's cool and encoding again."),
    settings="alerts", defaults={"heat": True, "email": True, "webhook": ""},
    fields=[
        {"key": "heat", "type": "bool", "label": "Tell me when a GPU gets too hot and is paused"},
        {"key": "email", "type": "bool", "label": "By email (uses Settings → Notifications → Daily email's mail server)"},
        {"key": "webhook", "type": "secret", "label": "Webhook address (optional): ntfy or Discord",
         "help": "ntfy: https://ntfy.sh/<a topic only you know> (install the ntfy app to get it on your phone). "
                 "Discord: a channel's Integrations → Webhooks → Copy URL. Kept hidden like a password; leave empty to keep it."},
    ],
    settings_page="notify", validate=validate,
    hooks={"heat": heat},
)
