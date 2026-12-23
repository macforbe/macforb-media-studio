"""Cloud backup (1.58.0): send the nightly backup to a cloud service, as a feature.

The local backup (Settings -> General -> Backup, macenc_backup.py) and this one
switch on and off separately. When cloud backup is on, the dashboard uploads
one backup a night at the local backup's time (creating a throwaway archive
first when local backups are off, so nothing extra is left on disk), and
"Upload now" sends a fresh one at once.

Connecting is one click: the device flow. Connect asks Google for a short
code, the user types it in on Google's own page (google.com/device), and a
background job polls until Google says it's done. No redirect, no callback,
no client secret, no redirect URI to register -- a "TV and Limited Input
device" client is a public client, so only a client ID is needed (the
built-in one in cloud_backup.py, or the user's own, pasted in below).

The OAuth 2.0 / upload work lives in cloud_backup.py (standard library only,
no macenc imports, so other apps can reuse it). This file only connects it to
macenc: the Settings card, the Connect / Upload / Disconnect routes, and jobs.
Only the drive.file scope is used: the app can touch only files it creates.
"""
import tempfile
import threading
import time
from pathlib import Path

import cloud_backup
from macenc_features import Feature

_upload_lock = threading.Lock()   # one upload at a time: a job and a button press can't collide

# The drop-down follows cloud_providers/: a new provider file shows up here
# with no edit to this file. Built once, when the feature loads (cloud_backup
# is stdlib-only, so this stays light in every macenc process).
_PROVIDER_OPTIONS = [[provider_id, cloud_backup.PROVIDERS[provider_id].title]
                     for provider_id in cloud_backup.provider_ids()]


def _cfg():
    import macenc_core as core
    return core.load_config()


def _store():
    """Where cloud_backup.py keeps its tokens (mode 600, never in a backup archive)."""
    import cloud_backup
    import macenc_core as core
    return cloud_backup.TokenStore(core.DATA / "cloud-backup" / "tokens.json")


def _settings(cfg=None):
    return (cfg or _cfg()).get("cloud_backup") or {}


def _effective_client_id(section):
    """The user's own client ID if they pasted one, else the built-in one."""
    import cloud_backup
    return (section.get("client_id") or "").strip() or cloud_backup.BUILTIN_CLIENT_IDS.get(section.get("provider", "google"), "")


# --------------------------------------------------------------- settings --
def validate(section, cfg):
    """Refuse to switch cloud backup on until a client ID exists (built-in or pasted)."""
    if not section.get("enabled"):
        return
    import cloud_backup
    if section.get("provider") not in cloud_backup.provider_ids():
        raise ValueError("Pick a cloud backup service from the drop-down.")
    if not _effective_client_id(section):
        raise ValueError("Cloud backup: no client ID yet for this service. Paste your own client ID "
                         "from the service's developer console, or ask the maintainer to set the built-in one.")


# --------------------------------------------------------------- web routes --
def api_status(query):
    """GET /api/cloud-backup -> providers, switch state, connection, last upload, pending code."""
    import cloud_backup
    import macenc_core as core
    section, store = _settings(), _store()
    with core.db() as con:
        last = core.meta_get(con, "last_cloud_backup")
        last_file = core.meta_get(con, "last_cloud_backup_file")
    pending = store.load_pending() if not store.load_tokens() else None
    provider = cloud_backup.PROVIDERS.get(section.get("provider", "google"))
    setup = ({"url": provider.setup_url, "steps": list(provider.setup_steps)}
             if provider and provider.setup_url else None)
    return {"providers": [{"id": provider_id, "title": cloud_backup.PROVIDERS[provider_id].title}
                          for provider_id in cloud_backup.provider_ids()],
            "provider": section.get("provider", "google"), "enabled": bool(section.get("enabled")),
            "connected": bool(store.load_tokens()), "client_id_set": bool(_effective_client_id(section)),
            "setup": setup,
            "pending": ({"verification_url": pending.get("verification_url", ""),
                        "verification_url_complete": pending.get("verification_url_complete", ""),
                        "user_code": pending.get("user_code", "")}
                       if pending and pending.get("kind") == "device" else None),
            "last": float(last) if last else None, "last_file": last_file or ""}


def post_connect(body):
    """POST /api/cloud-backup/connect -> a sign-in code to type in on Google's page.

    The background poll_pending_connect job finishes the login; no redirect or
    callback is involved, so the session cookie never has to cross sites.
    """
    import cloud_backup
    section = _settings()
    if not _effective_client_id(section):
        raise ValueError("No client ID yet: follow the setup steps in the card, paste the Client ID in, "
                         "click Save, then click Connect again.")
    try:
        return cloud_backup.begin_device_authorization(section.get("provider", "google"),
                                                        _effective_client_id(section), _store())
    except cloud_backup.CloudBackupError as error:
        raise ValueError(str(error))


def poll_pending_connect():
    """Background job (every 30 s): finish a device login once the user has
    entered the code on Google's page. Never raises."""
    import cloud_backup
    import macenc_core as core
    if _store().load_tokens():
        return
    try:
        if cloud_backup.poll_device_authorization(_settings().get("provider", "google"), _store()) == "connected":
            with core.db() as con:
                core.meta_set(con, "cloud_connected_at", time.time())
            core.log_line("Cloud backup connected.")
    except cloud_backup.CloudBackupError as error:
        core.log_line(f"Cloud backup sign-in failed: {error}")



def _archive_for_upload(cfg, scratch):
    """The file to upload: the fresh local backup when local backups are on,
    otherwise a throwaway archive in `scratch` (deleted with the temp folder)."""
    import macenc_backup as backup
    if cfg.get("backup", {}).get("enabled", True):
        backup.backup_now(cfg)
        folder = Path(cfg["backup"]["folder"]).expanduser()
        return folder / f"macenc-backup-{time.strftime('%Y-%m-%d')}.tar.gz", False
    target = Path(scratch) / f"macenc-backup-{time.strftime('%Y-%m-%d')}.tar.gz"
    backup._make_archive(target, cfg)   # same archive, just not left on disk
    return target, True


def _upload_one(cfg, path):
    import cloud_backup
    import macenc_core as core
    section = _settings(cfg)
    result = cloud_backup.upload_backup(section.get("provider", "google"), str(path), path.name,
                                        _effective_client_id(section), token_store=_store(),
                                        keep=max(1, int(section.get("keep", 14) or 14)),
                                        name_prefix="macenc-backup-")
    with core.db() as con:
        core.meta_set(con, "last_cloud_backup", time.time())
        core.meta_set(con, "last_cloud_backup_file", str(path))
    return result


def post_upload(body):
    """POST /api/cloud-backup/upload -> make a fresh backup and upload it now."""
    import cloud_backup
    cfg = _cfg()
    if not _settings(cfg).get("enabled"):
        raise ValueError("Cloud backup is switched off: turn it on in Settings → General → Cloud backup.")
    with _upload_lock:
        try:
            with tempfile.TemporaryDirectory() as scratch:
                path, throwaway = _archive_for_upload(cfg, scratch)
                if not path.is_file():
                    raise ValueError(f"Backup file was not made: {path}")
                result = _upload_one(cfg, path)
        except cloud_backup.CloudBackupError as error:
            raise ValueError(str(error))
    return {"message": f"Backup uploaded: {result['name']}" + (f" ({result['pruned']} older one(s) removed)" if result["pruned"] else "")}


def post_disconnect(body):
    """POST /api/cloud-backup/disconnect -> forget the saved tokens (uploads stop)."""
    _store().clear_tokens()
    return {"message": "Disconnected. The saved cloud backup login was forgotten; uploads stop until you connect again."}



# ---------------------------------------------------------------- nightly --
def scheduled_upload():
    """Upload one backup a night at the local backup's time, when cloud backup is on.

    Runs from the feature jobs (every 5 minutes); skips when already uploaded
    today. Never raises: a failure is logged and retried after the next interval.
    """
    cfg = _cfg()
    if not _settings(cfg).get("enabled") or not _store().load_tokens():
        return
    try:
        hour, minute = map(int, str(cfg["backup"].get("time", "03:30")).split(":"))
    except (ValueError, TypeError):
        return
    now = time.localtime()
    if (now.tm_hour, now.tm_min) < (hour, minute):
        return
    import macenc_core as core
    with core.db() as con:
        last = float(core.meta_get(con, "last_cloud_backup", 0) or 0)
    if last and time.localtime(last).tm_yday == now.tm_yday and time.localtime(last).tm_year == now.tm_year:
        return
    import cloud_backup
    with _upload_lock:
        try:
            with tempfile.TemporaryDirectory() as scratch:
                path, throwaway = _archive_for_upload(cfg, scratch)
                if not path.is_file():
                    return
                _upload_one(cfg, path)
            core.log_line(f"Cloud backup uploaded: {path.name}")
        except cloud_backup.CloudBackupError as error:
            core.log_line(f"Cloud backup failed: {error}")


FEATURE = Feature(
    name="cloud_backup", title="Cloud backup",
    description=("Send the nightly backup to a cloud service, on its own on/off switch "
                "beside the local backup. Google Drive only asks for drive.file access: "
                "the app can touch only the backup files it creates. Connecting is one "
                "click: Connect shows a short code to type in on Google's sign-in page. "
                "No client secret and no redirect URI -- a public device client needs "
                "only a client ID, built in or pasted below. Tokens are saved mode 600 "
                "and never go into a backup archive."),
    settings="cloud_backup",
    defaults={"enabled": False, "provider": "google", "client_id": "", "keep": 14},
    fields=[
        {"key": "enabled", "type": "bool", "switch": True,
         "label": "Upload a backup to the cloud every night",
         "on": "On: one backup a night, at the local backup's time, plus Upload now below.",
         "off": "Off: nothing is uploaded. The local backup is unaffected."},
        {"key": "provider", "type": "select", "label": "Cloud backup service",
         "options": _PROVIDER_OPTIONS,
         "help": "One file per service in cloud_providers/ (see that folder's README); only services that can upload are listed."},
        {"key": "client_id", "type": "text", "label": "Client ID (optional)",
         "help": "Leave empty to use the service's built-in one. To use your own, create a public "
                 "(device) client in the service's developer console: no secret or redirect URI is needed."},
        {"key": "keep", "type": "int", "min": 1, "max": 365, "label": "Cloud backups to keep",
         "help": "Older uploaded backups are removed once the upload finishes."},
    ],
    settings_page="general", validate=validate,
    get={"/api/cloud-backup": api_status},
    post={"/api/cloud-backup/connect": post_connect, "/api/cloud-backup/upload": post_upload,
          "/api/cloud-backup/disconnect": post_disconnect},
    jobs=[{"name": "connect", "every": 30, "run": poll_pending_connect},
          {"name": "nightly", "every": 300, "run": scheduled_upload}],
)

