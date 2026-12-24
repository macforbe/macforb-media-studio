"""Google Drive provider for cloud_backup.py: redirect login, drive.file scope only.

One file per cloud service, in this folder (see README.md here). Nothing else
in macenc names Google: cloud_backup.py discovers this file, and the Settings
drop-down, Connect, nightly upload and keep-count all follow from it.

Login is the familiar one: Connect takes the browser to Google's sign-in
page, and Google sends it back to /api/cloud-backup/callback. That needs a
"Web application" OAuth client with a client secret and the redirect URI
registered in the Google Cloud Console (see setup_steps below).
"""
import json
import secrets
import urllib.parse

import cloud_backup
from cloud_backup import CloudProvider


class GoogleDriveProvider(CloudProvider):
    """Google Drive, using only the drive.file scope (files this app creates)."""

    id = "google"
    title = "Google Drive"
    auth_url = "https://accounts.google.com/o/oauth2/v2/auth"
    token_url = "https://oauth2.googleapis.com/token"
    scopes = ("https://www.googleapis.com/auth/drive.file",)
    extra_auth_params = {"access_type": "offline", "prompt": "consent",
                         "include_granted_scopes": "true"}
    # Shown in the Settings card until the client is set up (built-in or pasted).
    setup_url = "https://console.cloud.google.com/apis/credentials"
    setup_steps = (
        "In Google Cloud Console, create a project (or pick one), then enable the Google Drive API: "
        "APIs & Services → Library → Google Drive API → Enable.",
        "APIs & Services → OAuth consent screen: set the app name and set Publishing status to "
        "In production. (No verification is needed for the drive.file scope.)",
        "APIs & Services → Credentials → Create credentials → OAuth client ID → Application type: "
        "Web application → Create. Under Authorized redirect URIs, add your dashboard address "
        "plus /api/cloud-backup/callback, exactly as shown in the Redirect URI field below.",
        "Copy the Client ID and Client secret, paste both in above, click Save, then click Connect. "
        "You will be taken to Google to sign in, then brought back here connected.",
    )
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
        uploaded = cloud_backup._http_json("POST", self._upload_url, data=body, timeout=300, headers={
            **headers, "Content-Type": f"multipart/related; boundary={boundary}"})
        if not uploaded.get("id"):
            raise cloud_backup.CloudBackupError("Google Drive did not confirm the upload.")
        pruned = 0
        if keep:
            query = urllib.parse.urlencode({
                "q": f"name contains '{name_prefix}' and trashed=false",
                "orderBy": "createdTime desc", "pageSize": "100",
                "fields": "files(id,name,createdTime)"})
            for old in cloud_backup._http_json("GET", f"{self._files_url}?{query}", headers=headers).get("files", [])[keep:]:
                cloud_backup._http_json("DELETE", f"{self._files_url}/{old['id']}", headers=headers)
                pruned += 1
        return {"id": uploaded["id"], "name": name, "pruned": pruned}


# Built-in client ID for this provider, set once by the maintainer from the
# Google Cloud Console (a "Web application" client, Drive API enabled, consent
# screen published). The client ID is a public identifier, so it is safe in the
# repo; the client secret is NOT: set MACENC_GOOGLE_CLIENT_SECRET on the
# server instead. With both in place, users just sign in — no fields to fill.
# Leave this empty and users paste their own ID and secret instead.
BUILTIN_CLIENT_ID = ""

PROVIDER = GoogleDriveProvider()
