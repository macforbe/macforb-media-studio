"""Cloud backup (1.56.0): send the nightly backup to Google Drive, as a feature.

The local backup (Settings -> General -> Backup, macenc_backup.py) and this one
switch on and off separately. When cloud backup is on, the dashboard uploads
one backup a night at the local backup's time (creating a throwaway archive
first when local backups are off, so nothing extra is left on disk), and
"Upload now" sends a fresh one at once.

The OAuth 2.0 / upload work lives in cloud_backup.py (standard library only,
no macenc imports, so other apps can reuse it). This file only connects it to
macenc: the Settings card, the Connect / callback / Upload / Disconnect routes,
and the nightly job.

Setup, once, in the Google Cloud Console: create a project, enable the Google
Drive API, and add an OAuth 2.0 "Web application" client whose Authorized
redirect URI is exactly the Redirect URI below (https:// in production).
Then paste the client ID and secret here. Only the drive.file scope is used:
the app can touch only the backup files it creates.
"""
import tempfile
import threading
import time
from pathlib import Path

from macenc_features import Feature

_upload_lock = threading.Lock()   # one upload at a time: a job and a button press can't collide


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


def _redirect(location):
    """A 302 answer for a feature GET route (web/macenc_web.py handles tuples)."""
    import macenc_features as features
    return 302, features.Raw(b"", "text/plain", [("Location", location)])


# --------------------------------------------------------------- settings --
def validate(section, cfg):
    """Refuse to switch cloud backup on before the Google client is set up."""
    if not section.get("enabled"):
        return
    import cloud_backup
    if section.get("provider") not in cloud_backup.provider_ids():
        raise ValueError("Pick a cloud backup service from the drop-down.")
    if not (section.get("client_id") or "").strip():
        raise ValueError("Cloud backup: enter the client ID from the Google Cloud Console first.")
    if not (section.get("client_secret") or "").strip():
        raise ValueError("Cloud backup: enter the client secret from the Google Cloud Console first.")
    redirect_uri = (section.get("redirect_uri") or "").strip()
    if not redirect_uri:
        raise ValueError("Cloud backup: enter the redirect URI (it must match the Google Cloud Console exactly).")
    parsed = _parse(redirect_uri)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("Cloud backup: the redirect URI must start with https:// (http:// only for 127.0.0.1 / localhost).")
    if parsed.scheme == "http" and parsed.hostname not in ("127.0.0.1", "localhost"):
        raise ValueError("Cloud backup: Google only allows plain http:// to 127.0.0.1 or localhost; use https:// everywhere else.")


def _parse(url):
    import urllib.parse
    return urllib.parse.urlparse(url)


# --------------------------------------------------------------- web routes --
def api_status(query):
    """GET /api/cloud-backup -> providers, switch state, connection, last upload (no secrets)."""
    import cloud_backup
    import macenc_core as core
    section, store = _settings(), _store()
    with core.db() as con:
        last = core.meta_get(con, "last_cloud_backup")
        last_file = core.meta_get(con, "last_cloud_backup_file")
    return {"providers": [{"id": provider_id, "title": cloud_backup.PROVIDERS[provider_id].title}
                          for provider_id in cloud_backup.provider_ids()],
            "provider": section.get("provider", "google"), "enabled": bool(section.get("enabled")),
            "connected": bool(store.load_tokens()), "client_id_set": bool(section.get("client_id")),
            "last": float(last) if last else None, "last_file": last_file or ""}


def api_connect(query):
    """GET /api/cloud-backup/connect (logged in) -> send the browser to the provider's login."""
    import cloud_backup
    section = _settings()
    try:
        url = cloud_backup.begin_authorization(section.get("provider", "google"), section.get("client_id", ""),
                                               section.get("redirect_uri", ""), _store())
    except cloud_backup.CloudBackupError as error:
        raise ValueError(str(error))
    return _redirect(url)


def api_callback(query, logged_in, headers):
    """PUBLIC GET /api/cloud-backup/callback -> the provider sends the user (and a code) back here.

    Public on purpose: the session cookie is SameSite=Strict, so the cross-site
    redirect from the provider does not carry the login. The single-use,
    10-minute state stored by api_connect is the check instead.
    """
    import cloud_backup
    import macenc_features as features
    import macenc_core as core
    section, store = _settings(), _store()
    try:
        cloud_backup.complete_authorization(
            section.get("provider", "google"), section.get("client_id", ""), section.get("client_secret", ""),
            section.get("redirect_uri", ""), (query.get("code") or [None])[0],
            (query.get("state") or [None])[0], store)
    except cloud_backup.CloudBackupError as error:
        body = (f"Cloud backup connection failed: {error}. "
                '<a href="/">Back to macenc</a>').encode()
        return 200, features.Raw(body, "text/html")
    with core.db() as con:
        core.meta_set(con, "cloud_connected_at", time.time())
    return _redirect("/")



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
                                        section.get("client_id", ""), section.get("client_secret", ""),
                                        _store(), max(1, int(section.get("keep", 14) or 14)),
                                        "macenc-backup-")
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
                "the app can touch only the backup files it creates. Set up once in the "
                "Google Cloud Console (enable the Drive API, make an OAuth 2.0 web client, "
                "add the redirect URI exactly), then Connect. Tokens are saved mode 600 "
                "and never go into a backup archive."),
    settings="cloud_backup",
    defaults={"enabled": False, "provider": "google", "client_id": "", "client_secret": "",
              "redirect_uri": "", "keep": 14},
    fields=[
        {"key": "enabled", "type": "bool", "switch": True,
         "label": "Upload a backup to the cloud every night",
         "on": "On: one backup a night, at the local backup's time, plus Upload now below.",
         "off": "Off: nothing is uploaded. The local backup is unaffected."},
        {"key": "provider", "type": "select", "label": "Cloud backup service",
         "options": [["google", "Google Drive"]],
         "help": "More services can be added in cloud_backup.py (PROVIDERS); only services that can upload are listed."},
        {"key": "client_id", "type": "text", "label": "Client ID",
         "help": "Google Cloud Console → APIs & Services → Credentials → your web OAuth client."},
        {"key": "client_secret", "type": "secret", "label": "Client secret",
         "help": "Leave empty to keep the saved one. Never share it."},
        {"key": "redirect_uri", "type": "url", "label": "Redirect URI",
         "placeholder": "https://encode.macforbe.com/api/cloud-backup/callback",
         "help": "Copy this address exactly into the client's Authorized redirect URIs. https:// everywhere except 127.0.0.1 / localhost."},
        {"key": "keep", "type": "int", "min": 1, "max": 365, "label": "Cloud backups to keep",
         "help": "Older uploaded backups are removed once the upload finishes."},
    ],
    settings_page="general", validate=validate,
    get={"/api/cloud-backup": api_status, "/api/cloud-backup/connect": api_connect},
    public_get={"/api/cloud-backup/callback": api_callback},
    post={"/api/cloud-backup/upload": post_upload, "/api/cloud-backup/disconnect": post_disconnect},
    jobs=[{"name": "nightly", "every": 300, "run": scheduled_upload}],
)

