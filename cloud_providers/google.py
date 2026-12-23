"""Google Drive provider for cloud_backup.py: device flow, drive.file scope only.

One file per cloud service, in this folder (see README.md here). Nothing else
in macenc names Google: cloud_backup.py discovers this file, and the Settings
drop-down, Connect, nightly upload and keep-count all follow from it.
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
    token_url = "https://oauth2.googleapis.com/token"
    device_code_url = "https://oauth2.googleapis.com/device/code"   # public "TV and Limited Input device" client
    scopes = ("https://www.googleapis.com/auth/drive.file",)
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


# The shared public client ID for this provider (only an identifier: no secret).
# Set once, by the maintainer, from the Google Cloud Console: a "TV and Limited
# Input device" client in a project with the Drive API enabled and the consent
# screen published. Leave empty and users paste their own ID instead.
BUILTIN_CLIENT_ID = ""

PROVIDER = GoogleDriveProvider()
