#!/usr/bin/env python3
"""Upload a backup file to a cloud backup service (standard library only).

Reusable on purpose: this file has no macenc imports. Copy it into another
Python web app and give it a client id / client secret, a redirect URI and a
place to keep tokens (a TokenStore). The host app supplies the backup file;
this module does the OAuth 2.0 handshake (with PKCE) and the upload.

Providers live in PROVIDERS, one class each. Google Drive is the first one;
add a service by adding a class with the same upload_file() shape and
registering it there -- the host app's drop-down then offers it too.

Security notes:
  * Request only the narrowest scope the service offers. Google Drive uses
    "drive.file" (files this app creates only), never full Drive access.
  * Tokens and the pending OAuth state live in one JSON file, mode 600,
    and are never sent to a browser or put in a backup archive.
  * The state is random, single-use and expires after 10 minutes; the callback
    must be a state-checked route (the session cookie cannot be sent back
    across a provider redirect, so the state is the check).
  * HTTPS is required for the redirect URI except http://127.0.0.1 or
    http://localhost (providers block plain http on real addresses).

No pip packages: urllib only, so apps that stay stdlib-only can use it.
"""
import base64
import hashlib
import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


class CloudBackupError(Exception):
    """A cloud backup problem, in plain English (safe to show the user)."""


def _base64_url(data):
    """Base64 without padding, as OAuth 2.0 PKCE needs it."""
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def pkce_pair():
    """(verifier, challenge) for the OAuth 2.0 PKCE check (S256)."""
    verifier = secrets.token_urlsafe(64)
    challenge = _base64_url(hashlib.sha256(verifier.encode()).digest())
    return verifier, challenge


def _http_json(method, url, data=None, headers=None, timeout=60):
    """One HTTP request, JSON in and out. Raises CloudBackupError on failure."""
    request = urllib.request.Request(url, data=data, method=method)
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read()
    except urllib.error.HTTPError as error:
        detail = ""
        try:
            detail = (json.loads(error.read()).get("error") or {}).get("message", "")
        except (ValueError, AttributeError):
            pass
        raise CloudBackupError(f"The service answered {error.code}" + (f": {detail}" if detail else "")) from None
    except urllib.error.URLError as error:
        raise CloudBackupError(f"Could not reach the service: {error.reason}") from None
    if not body:
        return {}
    try:
        return json.loads(body)
    except ValueError:
        raise CloudBackupError("The service sent a reply that is not JSON.") from None


# ------------------------------------------------------------- token file --
class TokenStore:
    """One mode-600 JSON file holding the saved tokens and a pending OAuth state.

    Written atomically (private temp file, then rename), so a crash mid-write
    can never leave half a token behind. Give it a path inside the app's data
    folder, e.g. <data>/cloud-backup/tokens.json.
    """

    def __init__(self, path):
        self.path = Path(path)

    def _read(self):
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _write(self, data):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = self.path.with_name(f".{self.path.name}.{os.getpid()}.tmp")
        handle = os.open(temp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(handle, "w") as file_handle:
                file_handle.write(json.dumps(data, indent=2) + "\n")
            os.replace(temp_path, self.path)
        except BaseException:
            temp_path.unlink(missing_ok=True)
            raise

    def load_tokens(self):
        """The saved OAuth tokens, or None if never connected."""
        tokens = self._read().get("tokens")
        return tokens if isinstance(tokens, dict) and tokens.get("access_token") else None

    def save_tokens(self, tokens):
        data = self._read()
        data["tokens"] = tokens
        self._write(data)

    def clear_tokens(self):
        data = self._read()
        data.pop("tokens", None)
        if data:
            self._write(data)
        else:
            self.path.unlink(missing_ok=True)

    def save_pending(self, state, code_verifier, expires):
        """Remember one in-progress login (state + PKCE verifier) for 10 minutes."""
        data = self._read()
        data["pending"] = {"state": state, "code_verifier": code_verifier, "expires": expires}
        self._write(data)

    def load_pending(self):
        """The pending login, or None if there is none or it has expired."""
        pending = self._read().get("pending")
        if not isinstance(pending, dict) or not pending.get("state"):
            return None
        if pending.get("expires", 0) <= time.time():
            self.clear_pending()
            return None
        return pending

    def clear_pending(self):
        data = self._read()
        if data.pop("pending", None) is not None:
            self._write(data)



# --------------------------------------------------------------- providers --
class CloudProvider:
    """One cloud backup service: how to log in, and how to upload a file."""

    id = ""
    title = ""
    auth_url = ""
    token_url = ""
    scopes = ()            # only the narrowest scopes that can do the job
    extra_auth_params = {}  # provider-specific consent-screen options

    def authorization_url(self, state, code_challenge, redirect_uri, client_id):
        """The URL to send the user's browser to, to log in and consent."""
        params = {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "scope": " ".join(self.scopes),
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        params.update(self.extra_auth_params)
        return self.auth_url + "?" + urllib.parse.urlencode(params)

    def _token_request(self, form):
        """Trade a code or a refresh token for (fresh) tokens."""
        answer = _http_json("POST", self.token_url,
                            data=urllib.parse.urlencode(form).encode(),
                            headers={"Content-Type": "application/x-www-form-urlencoded"})
        if not answer.get("access_token"):
            raise CloudBackupError("The service did not give back an access token.")
        tokens = dict(answer)
        tokens["expiry"] = time.time() + int(answer.get("expires_in") or 3600)
        return tokens

    def exchange_code(self, code, code_verifier, redirect_uri, client_id, client_secret):
        """Turn the one-time code from the consent screen into tokens."""
        return self._token_request({
            "grant_type": "authorization_code", "code": code,
            "code_verifier": code_verifier, "redirect_uri": redirect_uri,
            "client_id": client_id, "client_secret": client_secret,
        })

    def refresh(self, refresh_token, client_id, client_secret):
        """Ask for a fresh access token using the saved refresh token."""
        return self._token_request({
            "grant_type": "refresh_token", "refresh_token": refresh_token,
            "client_id": client_id, "client_secret": client_secret,
        })

    def fresh_credentials(self, tokens, client_id, client_secret, token_store=None):
        """Tokens that are still valid, refreshing them if they are about to expire."""
        if tokens.get("expiry", 0) - 60 > time.time():
            return tokens
        if not (tokens.get("refresh_token") and client_id and client_secret):
            raise CloudBackupError("The connection has expired: connect again from Settings.")
        refreshed = self.refresh(tokens["refresh_token"], client_id, client_secret)
        refreshed.setdefault("refresh_token", tokens["refresh_token"])   # some services omit it on refresh
        if token_store is not None:
            token_store.save_tokens(refreshed)
        return refreshed

    def upload_file(self, path, name, credentials, keep, name_prefix, client_id="", client_secret="",
                    token_store=None):
        """Upload one local file named `name`, then keep only the newest `keep`."""
        raise NotImplementedError(f"{self.title} upload is not written yet")



class GoogleDriveProvider(CloudProvider):
    """Google Drive, using only the drive.file scope (files this app creates)."""

    id = "google"
    title = "Google Drive"
    auth_url = "https://accounts.google.com/o/oauth2/v2/auth"
    token_url = "https://oauth2.googleapis.com/token"
    scopes = ("https://www.googleapis.com/auth/drive.file",)
    extra_auth_params = {"access_type": "offline", "prompt": "consent",
                         "include_granted_scopes": "true"}
    _upload_url = "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart"
    _files_url = "https://www.googleapis.com/drive/v3/files"

    def upload_file(self, path, name, credentials, keep, name_prefix, client_id="", client_secret="",
                     token_store=None):
        credentials = self.fresh_credentials(credentials, client_id, client_secret, token_store)
        headers = {"Authorization": f"Bearer {credentials['access_token']}"}
        boundary = secrets.token_hex(16)
        metadata = json.dumps({"name": name, "mimeType": "application/x-gzip"}).encode()
        with open(path, "rb") as file_handle:
            content = file_handle.read()          # backups are a few MB; one request is fine
        body = b"\r\n".join([
            f"--{boundary}".encode(), b"Content-Type: application/json; charset=UTF-8", b"", metadata,
            f"--{boundary}".encode(), b"Content-Type: application/x-gzip", b"", content,
            f"--{boundary}--".encode(), b"",
        ])
        uploaded = _http_json("POST", self._upload_url, data=body, timeout=300, headers={
            **headers, "Content-Type": f"multipart/related; boundary={boundary}"})
        if not uploaded.get("id"):
            raise CloudBackupError("Google Drive did not confirm the upload.")
        pruned = 0
        if keep:
            query = urllib.parse.urlencode({
                "q": f"name contains '{name_prefix}' and trashed=false",
                "orderBy": "createdTime desc", "pageSize": "100",
                "fields": "files(id,name,createdTime)"})
            for old in _http_json("GET", f"{self._files_url}?{query}", headers=headers).get("files", [])[keep:]:
                _http_json("DELETE", f"{self._files_url}/{old['id']}", headers=headers)
                pruned += 1
        return {"id": uploaded["id"], "name": name, "pruned": pruned}


# Add a service here (and it appears in the host app's drop-down at once).
PROVIDERS = {"google": GoogleDriveProvider()}


def get_provider(provider_id):
    """The provider for an id from the drop-down, or a plain-English error."""
    provider = PROVIDERS.get(provider_id or "")
    if provider is None:
        raise CloudBackupError(f"Unknown cloud backup service: {provider_id!r}")
    return provider


def provider_ids():
    """Ids of every service that can actually upload, in drop-down order."""
    return list(PROVIDERS)


# ------------------------------------------------------------- the flow --
def begin_authorization(provider_id, client_id, redirect_uri, token_store):
    """Start a login: remember a fresh state + PKCE verifier, return the URL to visit."""
    if not (client_id or "").strip():
        raise CloudBackupError("Enter the client ID first (from the provider's developer console).")
    if not (redirect_uri or "").strip():
        raise CloudBackupError("Enter the redirect URI first (it must match the provider's console exactly).")
    state = secrets.token_urlsafe(32)
    code_verifier, code_challenge = pkce_pair()
    token_store.save_pending(state, code_verifier, time.time() + 600)
    return get_provider(provider_id).authorization_url(state, code_challenge, redirect_uri, client_id)


def complete_authorization(provider_id, client_id, client_secret, redirect_uri, code, state, token_store):
    """Finish a login at the callback: check the state, trade the code, save the tokens."""
    pending = token_store.load_pending()
    token_store.clear_pending()                     # single use, right or wrong
    if not pending or not state or not secrets.compare_digest(state, pending["state"]):
        raise CloudBackupError("The login link was not recognised (it may have expired: try connecting again).")
    if not code:
        raise CloudBackupError("The service did not send a login code.")
    tokens = get_provider(provider_id).exchange_code(
        code, pending["code_verifier"], redirect_uri, client_id, client_secret)
    token_store.save_tokens(tokens)
    return tokens


def upload_backup(provider_id, path, name, client_id, client_secret, token_store, keep, name_prefix):
    """Upload one file to the connected service, keeping only the newest `keep` copies."""
    tokens = token_store.load_tokens()
    if not tokens or not tokens.get("refresh_token"):
        raise CloudBackupError("Not connected yet: use the Connect button in Settings first.")
    return get_provider(provider_id).upload_file(
        path, name, tokens, keep, name_prefix,
        client_id=client_id, client_secret=client_secret, token_store=token_store)

