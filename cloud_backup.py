#!/usr/bin/env python3
"""Upload a backup file to a cloud backup service (standard library only).

Reusable on purpose: this file has no macenc imports. Copy it into another
Python web app (with the cloud_providers/ folder beside it) and give it a
client id, a place to keep tokens (a TokenStore) and the backup file; this
module does the OAuth 2.0 handshake (with PKCE) and the upload.

Providers are one file each in cloud_providers/ (see that folder's README):
drop a new file in there and it is discovered at start-up -- no registry to
edit, no reading of this file needed to add a service. Google Drive is the
first one.

Security notes:
  * Request only the narrowest scope the service offers. Google Drive uses
    "drive.file" (files this app creates only), never full Drive access.
  * Every install uses its own OAuth client, pasted in by the person who
    runs it (client ID, secret, redirect URI) -- no shared client, so no
    one takes on another user's quotas, privacy or verification duties.
  * Tokens and the pending login live in one JSON file, mode 600, and are
    never sent to a browser or put in a backup archive.
  * The pending login is single-use and expires 10 minutes after Connect;
    a new Connect request replaces it.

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


def _http_bytes(url, headers=None, timeout=300):
    """One GET, raw bytes back (a file download). Raises CloudBackupError on failure."""
    request = urllib.request.Request(url, method="GET")
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        detail = ""
        try:
            detail = (json.loads(error.read()).get("error") or {}).get("message", "")
        except (ValueError, AttributeError):
            pass
        raise CloudBackupError(f"The service answered {error.code}" + (f": {detail}" if detail else "")) from None
    except urllib.error.URLError as error:
        raise CloudBackupError(f"Could not reach the service: {error.reason}") from None


def _post_form(url, form, timeout=60):
    """POST a form and return the parsed JSON reply, even for error replies.

    Device-flow polling needs the error code (authorization_pending,
    slow_down, expired_token) instead of an exception, so this helper returns
    whatever JSON came back. Network failures still raise CloudBackupError.
    """
    request = urllib.request.Request(
        url, data=urllib.parse.urlencode(form).encode(), method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read()
    except urllib.error.HTTPError as error:
        body = error.read()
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
        data.pop("needs_reauth", None)   # a fresh sign-in clears any Reconnect state
        self._write(data)

    def clear_tokens(self):
        data = self._read()
        data.pop("tokens", None)
        data.pop("needs_reauth", None)
        if data:
            self._write(data)
        else:
            self.path.unlink(missing_ok=True)

    def needs_reauth(self):
        """True when the saved sign-in was refused (revoked or expired) and must be renewed."""
        return bool(self._read().get("needs_reauth"))

    def set_needs_reauth(self):
        data = self._read()
        data["needs_reauth"] = time.time()
        self._write(data)

    def save_pending(self, pending):
        """Remember one in-progress login (a dict, with an "expires" time)."""
        data = self._read()
        data["pending"] = pending
        self._write(data)

    def load_pending(self):
        """The pending login, or None if there is none or it has expired."""
        pending = self._read().get("pending")
        if not isinstance(pending, dict) or not pending:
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
    setup_url = ""         # developer-console page for creating a client ID (shown until one is set)
    setup_steps = ()       # plain-English one-time setup, shown beside setup_url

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
        """Trade a code or a refresh token for (fresh) tokens.

        The client secret is sent only when one is given: public clients
        (device / desktop flows) have none, and sending an empty one is rejected.
        """
        answer = _post_form(self.token_url, form)   # returns error replies too, so invalid_grant is visible
        if answer.get("error"):
            detail = f" ({answer['error']})" if answer["error"] != "invalid_grant" else ""
            raise CloudBackupError(f"The service refused the token request{detail}: "
                                   f"{answer.get('error_description') or 'the saved sign-in may have been revoked.'}")
        if not answer.get("access_token"):
            raise CloudBackupError("The service did not give back an access token.")
        tokens = dict(answer)
        tokens["expiry"] = time.time() + int(answer.get("expires_in") or 3600)
        return tokens

    # ------------------------------------------------------- device flow --
    device_code_url = ""   # POST here to ask for a user code (device flow only)

    def request_device_code(self, client_id):
        """Ask the provider for a code the user types in on its own page."""
        if not self.device_code_url:
            raise CloudBackupError(f"{self.title} does not support the device flow.")
        answer = _post_form(self.device_code_url, {"client_id": client_id, "scope": " ".join(self.scopes)})
        if answer.get("error") or not answer.get("device_code"):
            raise CloudBackupError(answer.get("error_description") or answer.get("error")
                                  or "The service did not give back a sign-in code.")
        return answer

    def poll_device_token(self, device_code, client_id):
        """One poll for tokens after the user entered the code.

        Returns (tokens, slow_down): tokens is None while the user has not
        finished yet. Raises CloudBackupError when the code expired or the
        user refused.
        """
        answer = _post_form(self.token_url, {
            "client_id": client_id,
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "device_code": device_code})
        if answer.get("access_token"):
            tokens = dict(answer)
            tokens["expiry"] = time.time() + int(answer.get("expires_in") or 3600)
            return tokens, False
        error = answer.get("error") or ""
        if error == "slow_down":
            return None, True
        if error in ("authorization_pending", "expired_token_wait", ""):
            return None, False
        if error == "expired_token":
            raise CloudBackupError("The sign-in code expired. Click Connect again for a fresh one.")
        if error == "access_denied":
            raise CloudBackupError("The sign-in was refused on Google's page. Click Connect again if you want to try.")
        raise CloudBackupError(answer.get("error_description") or error or "The service did not give back tokens.")

    def exchange_code(self, code, code_verifier, redirect_uri, client_id, client_secret):
        """Turn the one-time code from the consent screen into tokens."""
        return self._token_request({
            "grant_type": "authorization_code", "code": code,
            "code_verifier": code_verifier, "redirect_uri": redirect_uri,
            "client_id": client_id, "client_secret": client_secret,
        })

    def refresh(self, refresh_token, client_id, client_secret=""):
        """Ask for a fresh access token using the saved refresh token (no secret for public clients)."""
        form = {"grant_type": "refresh_token", "refresh_token": refresh_token, "client_id": client_id}
        if client_secret:
            form["client_secret"] = client_secret
        return self._token_request(form)

    def fresh_credentials(self, tokens, client_id, client_secret="", token_store=None):
        """Tokens that are still valid, refreshing them if they are about to expire."""
        if tokens.get("expiry", 0) - 60 > time.time():
            return tokens
        if not (tokens.get("refresh_token") and client_id):
            if token_store is not None:
                token_store.set_needs_reauth()
            raise CloudBackupError("The connection has expired: connect again from Settings.")
        try:
            refreshed = self.refresh(tokens["refresh_token"], client_id, client_secret)
        except CloudBackupError as error:
            if "invalid_grant" not in str(error).lower():
                raise   # a network hiccup is not a revoked sign-in: leave the tokens alone
            if token_store is not None:
                token_store.set_needs_reauth()   # revoked or expired: the card now says Reconnect
            raise CloudBackupError(
                "The saved Google sign-in was refused (it may have been revoked). "
                "Click Connect Google Drive to sign in again.") from None
        refreshed.setdefault("refresh_token", tokens["refresh_token"])   # some services omit it on refresh
        if token_store is not None:
            token_store.save_tokens(refreshed)
        return refreshed

    def upload_file(self, path, name, credentials, keep, name_prefix, client_id="", client_secret="",
                    token_store=None):
        """Upload one local file named `name`, then keep only the newest `keep`."""
        raise NotImplementedError(f"{self.title} upload is not written yet")

    def list_files(self, credentials, name_prefix, client_id="", client_secret="", token_store=None):
        """List this app's uploaded files (newest first): [{id, name, size, created_at}]."""
        raise NotImplementedError(f"{self.title} listing is not written yet")

    def download_file(self, dest_path, file_id, credentials, client_id="", client_secret="", token_store=None):
        """Download one uploaded file to `dest_path` (a Path). Returns {id, name, size}."""
        raise NotImplementedError(f"{self.title} download is not written yet")



# ------------------------------------------------------------- providers --
# Providers are files, not code in this file: one *.py per service in
# cloud_providers/ next to this module, each defining PROVIDER (a
# CloudProvider). load_providers() rebuilds PROVIDERS from that folder; a
# file that fails to load or repeats an id is recorded in PROVIDER_ERRORS
# and skipped, so one bad provider never stops the app. Files starting with
# "_" are ignored. Providers never carry a client ID: every install pastes
# its own into Settings.
PROVIDERS = {}
PROVIDER_ERRORS = []


def load_providers(folder=None):
    """(Re)discover providers from `folder` (default: cloud_providers/ beside this file)."""
    import importlib.util
    import sys
    global PROVIDERS, PROVIDER_ERRORS
    folder = Path(folder) if folder else Path(__file__).resolve().parent / "cloud_providers"
    providers, errors = {}, []
    for path in sorted(folder.glob("*.py")) if folder.is_dir() else []:
        if path.name.startswith("_"):
            continue
        module_name = f"cloud_provider_{path.stem}"
        try:
            spec = importlib.util.spec_from_file_location(module_name, path)
            module = importlib.util.module_from_spec(spec)
            sys.modules[module_name] = module        # like a normal import, so providers can find cloud_backup again
            try:
                spec.loader.exec_module(module)
            except BaseException:
                sys.modules.pop(module_name, None)
                raise
            provider = module.PROVIDER
            if not isinstance(provider, CloudProvider) or not provider.id or not provider.title:
                raise ValueError(f"{path.name} does not define a PROVIDER with an id and a title")
            if provider.id in providers:
                errors.append(f"{path.name}: duplicate provider id {provider.id!r}, first file wins")
                continue
            providers[provider.id] = provider
        except Exception as error:                     # one bad provider never stops macenc
            errors.append(f"{path.name}: {type(error).__name__}: {error}")
    PROVIDERS, PROVIDER_ERRORS = providers, errors
    return PROVIDERS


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
def begin_device_authorization(provider_id, client_id, token_store):
    """Start a device login: ask the provider for a code, remember it, and
    return what the user needs to type it in (verification URL + user code)."""
    if not (client_id or "").strip():
        raise CloudBackupError("No client ID yet. Create one with the setup steps in the card above, "
                               "paste it in Client ID, click Save, then click Connect again.")
    answer = get_provider(provider_id).request_device_code(client_id)
    pending = {
        "kind": "device", "client_id": client_id,
        "device_code": answer.get("device_code", ""), "user_code": answer.get("user_code", ""),
        "verification_url": answer.get("verification_url", ""),
        "verification_url_complete": answer.get("verification_url_complete", ""),
        "expires": time.time() + int(answer.get("expires_in") or 900),
        "interval": max(1, int(answer.get("interval") or 5)), "poll_after": 0,
    }
    token_store.save_pending(pending)   # one login at a time: a new Connect replaces the old one
    return {"verification_url": pending["verification_url"],
            "verification_url_complete": pending["verification_url_complete"],
            "user_code": pending["user_code"], "expires_in": int(answer.get("expires_in") or 900),
            "interval": pending["interval"]}


def poll_device_authorization(provider_id, token_store):
    """One poll for a pending device login: "connected" once the user finished
    on the provider's page, "pending" while they are still typing, None when
    there is no login in progress. Raises CloudBackupError if the code
    expired or was refused (the pending login is cleared either way)."""
    pending = token_store.load_pending()
    if not pending or pending.get("kind") != "device" or not pending.get("device_code"):
        return None
    if pending.get("poll_after", 0) > time.time():
        return "pending"
    try:
        tokens, slow_down = get_provider(provider_id).poll_device_token(pending["device_code"],
                                                                        pending.get("client_id", ""))
    except CloudBackupError:
        token_store.clear_pending()
        raise
    if not tokens:
        pending["poll_after"] = time.time() + (pending["interval"] + 5 if slow_down else pending["interval"])
        token_store.save_pending(pending)
        return "pending"
    token_store.save_tokens(tokens)
    token_store.clear_pending()
    return "connected"


def begin_authorization(provider_id, client_id, redirect_uri, token_store):
    """Start a redirect login: remember a fresh state + PKCE verifier, return the URL to visit."""
    if not (client_id or "").strip():
        raise CloudBackupError("Enter the client ID first (from the provider's developer console).")
    if not (redirect_uri or "").strip():
        raise CloudBackupError("Enter the redirect URI first (it must match the provider's console exactly).")
    state = secrets.token_urlsafe(32)
    code_verifier, code_challenge = pkce_pair()
    token_store.save_pending({"state": state, "code_verifier": code_verifier,
                              "expires": time.time() + 600})
    return get_provider(provider_id).authorization_url(state, code_challenge, redirect_uri, client_id)


def complete_authorization(provider_id, client_id, client_secret, redirect_uri, code, state, token_store):
    """Finish a redirect login at the callback: check the state, trade the code, save the tokens."""
    pending = token_store.load_pending()
    token_store.clear_pending()                     # single use, right or wrong
    if not pending or not state or not secrets.compare_digest(state, pending.get("state", "")):
        raise CloudBackupError("The login link was not recognised (it may have expired: try connecting again).")
    if not code:
        raise CloudBackupError("The service did not send a login code.")
    tokens = get_provider(provider_id).exchange_code(
        code, pending["code_verifier"], redirect_uri, client_id, client_secret)
    token_store.save_tokens(tokens)
    return tokens


def upload_backup(provider_id, path, name, client_id, client_secret="", token_store=None, keep=14,
                  name_prefix=""):
    """Upload one file to the connected service, keeping only the newest `keep` copies."""
    if token_store is None:
        raise CloudBackupError("No token store given: connect first from Settings.")
    tokens = token_store.load_tokens()
    if not tokens or not tokens.get("refresh_token"):
        raise CloudBackupError("Not connected yet: use the Connect button in Settings first.")
    return get_provider(provider_id).upload_file(
        path, name, tokens, keep, name_prefix,
        client_id=client_id, client_secret=client_secret, token_store=token_store)


def list_cloud_backups(provider_id, client_id, client_secret="", token_store=None, name_prefix="macenc-backup-"):
    """List the backups uploaded to the connected service (newest first)."""
    if token_store is None:
        raise CloudBackupError("No token store given: connect first from Settings.")
    tokens = token_store.load_tokens()
    if not tokens or not tokens.get("refresh_token"):
        raise CloudBackupError("Not connected yet: use the Connect button in Settings first.")
    return get_provider(provider_id).list_files(
        tokens, name_prefix, client_id=client_id, client_secret=client_secret, token_store=token_store)


def download_cloud_backup(provider_id, dest_path, file_id, client_id, client_secret="", token_store=None):
    """Download one uploaded backup to `dest_path` (a Path)."""
    if token_store is None:
        raise CloudBackupError("No token store given: connect first from Settings.")
    tokens = token_store.load_tokens()
    if not tokens or not tokens.get("refresh_token"):
        raise CloudBackupError("Not connected yet: use the Connect button in Settings first.")
    return get_provider(provider_id).download_file(
        dest_path, file_id, tokens, client_id=client_id, client_secret=client_secret, token_store=token_store)


load_providers()   # discover cloud_providers/ next to this file, once, at import

