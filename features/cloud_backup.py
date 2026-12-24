"""Cloud backup (1.58.0): send the nightly backup to a cloud service, as a feature.

The local backup (Settings -> General -> Backup, macenc_backup.py) and this one
switch on and off separately. When cloud backup is on, the dashboard uploads
one backup a night at the local backup's time (creating a throwaway archive
first when local backups are off, so nothing extra is left on disk), and
"Upload now" sends a fresh one at once.

Connecting is the familiar one: Connect takes the browser to Google's
sign-in page, and Google sends it back to /api/cloud-backup/callback, where
the code is traded for tokens and the card shows Connected. That needs a
"Web application" OAuth client (client ID + client secret + the redirect URI
registered in the Google Cloud Console); the setup steps show in the card
until it is set. The callback is a public route on purpose: the session
cookie is SameSite=Strict, so it does not survive the cross-site redirect --
the single-use 10-minute state stored by Connect is the check instead.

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


def _configured(section):
    """True when this install's own client ID, secret and redirect URI are all pasted in."""
    return bool((section.get("client_id") or "").strip() and (section.get("client_secret") or "").strip()
                and (section.get("redirect_uri") or "").strip())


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
            "connected": bool(store.load_tokens()), "needs_reauth": bool(store.needs_reauth()),
            "client_id_set": bool((section.get("client_id") or "").strip()),
            "configured": _configured(section), "setup": setup,
            "pending": ({"verification_url": pending.get("verification_url", ""),
                        "verification_url_complete": pending.get("verification_url_complete", ""),
                        "user_code": pending.get("user_code", "")}
                       if pending and pending.get("kind") == "device" else None),
            "last": float(last) if last else None, "last_file": last_file or ""}


def api_connect(query):
    """GET /api/cloud-backup/connect (logged in) -> send the browser to Google's login."""
    import cloud_backup
    section = _settings()
    if not _configured(section):
        raise ValueError("Set up your Google client first: follow the setup steps in the card, paste the "
                         "Client ID, Client secret and Redirect URI in, click Save, then click Connect again.")
    try:
        url = cloud_backup.begin_authorization(section.get("provider", "google"), section.get("client_id", ""),
                                               section.get("redirect_uri", ""), _store())
    except cloud_backup.CloudBackupError as error:
        raise ValueError(str(error))
    return _redirect(url)


def api_callback(query, logged_in, headers):
    """PUBLIC GET /api/cloud-backup/callback -> Google sends the user (and a code) back here.

    Public on purpose: the session cookie is SameSite=Strict, so the cross-site
    redirect from Google does not carry the login. The single-use, 10-minute
    state stored by api_connect is the check instead.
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
                                        token_store=_store(),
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


def api_cloud_files(query):
    """GET /api/cloud-backup/files -> the backups uploaded to the cloud, newest first."""
    import cloud_backup
    section = _settings()
    if not _configured(section):
        raise ValueError("Paste in your Client ID, Client secret and Redirect URI above, click Save, then try again.")
    try:
        files = cloud_backup.list_cloud_backups(section.get("provider", "google"), section.get("client_id", ""),
                                               section.get("client_secret", ""), token_store=_store(),
                                               name_prefix="macenc-backup-")
    except cloud_backup.CloudBackupError as error:
        raise ValueError(str(error))
    return {"files": files}


def post_download(body):
    """POST /api/cloud-backup/download {file_id} -> fetch one cloud backup into the local backup folder.

    Downloading only lands the file where the local Backups list can see it: restoring still goes
    through that list's Verify, then Restore (safety copy, refuses while a worker runs).
    """
    import re
    import cloud_backup
    import macenc_backup as backup
    cfg, section = _cfg(), _settings()
    if not _configured(section):
        raise ValueError("Paste in your Client ID, Client secret and Redirect URI above, click Save, then try again.")
    file_id = (body or {}).get("file_id") or ""
    if not file_id:
        raise ValueError("Which cloud backup should be downloaded?")
    try:
        files = cloud_backup.list_cloud_backups(section.get("provider", "google"), section.get("client_id", ""),
                                                 section.get("client_secret", ""), token_store=_store(),
                                                 name_prefix="macenc-backup-")
    except cloud_backup.CloudBackupError as error:
        raise ValueError(str(error))
    entry = next((item for item in files if item.get("id") == file_id), None)
    if not entry or not re.fullmatch(r"macenc-backup-\d{4}-\d{2}-\d{2}\.tar\.gz", entry.get("name", "")):
        raise ValueError("That cloud backup is not one of macenc's backup files.")
    folder = Path(cfg["backup"]["folder"]).expanduser()
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / entry["name"]
    if dest.is_file():
        raise ValueError(f"{entry['name']} is already in the local backup folder.")
    try:
        cloud_backup.download_cloud_backup(section.get("provider", "google"), dest, file_id,
                                           section.get("client_id", ""), section.get("client_secret", ""),
                                           token_store=_store())
    except cloud_backup.CloudBackupError as error:
        raise ValueError(str(error))
    check = backup.verify_backup(dest)   # never raises: the card says what was found
    if check["ok"]:
        return {"message": f"Downloaded {entry['name']} and it passed its check. Use Verify, then Restore, in the Backups list."}
    return {"message": f"Downloaded {entry['name']}, but its check found problems: "
                       f"{'; '.join(check['problems'])} — do not restore it."}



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
                "the app can touch only the backup files it creates. Connect takes you to "
                "Google to sign in, then brings you back here connected. Tokens are saved "
                "mode 600 and never go into a backup archive."),
    settings="cloud_backup",
    defaults={"enabled": False, "provider": "google", "client_id": "", "client_secret": "",
              "redirect_uri": "", "keep": 14},
    fields=[
        {"key": "enabled", "type": "bool", "switch": True,
         "label": "Upload a backup to the cloud every night",
         "on": "On: one backup a night, at the local backup's time, plus Upload now below.",
         "off": "Off: nothing is uploaded. The local backup is unaffected."},
        {"key": "provider", "type": "select", "label": "Cloud backup service",
         "options": _PROVIDER_OPTIONS,
         "help": "One file per service in cloud_providers/ (see that folder's README); only services that can upload are listed."},
        {"key": "client_id", "type": "text", "label": "Client ID",
         "help": "Your own Web application client: Google Cloud Console → APIs & Services → Credentials."},
        {"key": "client_secret", "type": "secret", "label": "Client secret",
         "help": "Leave empty to keep the saved one. Never share it."},
        {"key": "redirect_uri", "type": "url", "label": "Redirect URI",
         "placeholder": "https://encode.macforbe.com/api/cloud-backup/callback",
         "help": "Copy this address exactly into the client's Authorized redirect URIs. https:// everywhere except 127.0.0.1 / localhost."},
        {"key": "keep", "type": "int", "min": 1, "max": 365, "label": "Cloud backups to keep",
         "help": "Older uploaded backups are removed once the upload finishes."},
    ],
    settings_page="general", validate=validate,
    get={"/api/cloud-backup": api_status, "/api/cloud-backup/connect": api_connect,
         "/api/cloud-backup/files": api_cloud_files},
    public_get={"/api/cloud-backup/callback": api_callback},
    post={"/api/cloud-backup/upload": post_upload, "/api/cloud-backup/disconnect": post_disconnect,
          "/api/cloud-backup/download": post_download},
    jobs=[{"name": "nightly", "every": 300, "run": scheduled_upload}],
)

