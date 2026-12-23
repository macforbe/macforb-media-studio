"""Template for a new cloud backup provider: copy this file, rename it, fill it in.

This file starts with "_", so cloud_backup.py ignores it. Rename it to the
service's id (e.g. dropbox.py) and it is picked up at the next start: the
Settings drop-down, Connect, nightly upload and keep-count all follow from it.
You do not need to edit cloud_backup.py or features/cloud_backup.py.

Rules:
  * Subclass cloud_backup.CloudProvider and set id / title / scopes (the
    narrowest scope that can upload). Pick the login flow: set device_code_url
    for the device flow (public client, no secret, no redirect URI -- like
    google.py), or auth_url for the web-server flow (authorization_url /
    exchange_code, with a client secret).
  * Implement upload_file(): call self.fresh_credentials(...) first, upload the
    file named `name` from `path`, then delete older files whose name starts
    with name_prefix, keeping only the newest `keep`. Return
    {"id": ..., "name": name, "pruned": <number deleted>}.
  * Call HTTP through the module -- cloud_backup._http_json(...) -- not a
    from-imported name, so one patch in tests covers every provider.
  * BUILTIN_CLIENT_ID: a shared public client ID (identifier only, no secret)
    if you have one; leave "" and users paste their own.
"""
import cloud_backup
from cloud_backup import CloudProvider


class ExampleProvider(CloudProvider):
    id = "example"                      # drop-down value; never change once shipped
    title = "Example cloud"
    token_url = "https://example.invalid/oauth/token"
    device_code_url = "https://example.invalid/oauth/device/code"
    scopes = ("example:files.write",)    # narrowest scope that can upload

    def upload_file(self, path, name, credentials, keep, name_prefix, client_id="", client_secret="",
                    token_store=None):
        credentials = self.fresh_credentials(credentials, client_id, client_secret, token_store)
        headers = {"Authorization": f"Bearer {credentials['access_token']}"}
        # ... upload `path` as `name` with cloud_backup._http_json("POST", ...) ...
        # ... then list this app's old files, delete all but the newest `keep` ...
        raise cloud_backup.CloudBackupError("Example provider: upload is not written yet.")


BUILTIN_CLIENT_ID = ""

PROVIDER = ExampleProvider()
