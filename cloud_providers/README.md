# Cloud backup providers

One file per cloud service, in this folder. `cloud_backup.py` discovers every
`*.py` file here at start-up (files starting with `_` are ignored, so
`_template.py` is documentation, not a provider) and registers the `PROVIDER`
it defines. Adding a service is then just dropping in a new file: the
Settings → General → Cloud backup drop-down, the Connect button, the nightly
upload and the keep-count all follow from it. No edits to `cloud_backup.py`,
`features/cloud_backup.py` or `web/features/cloud_backup.js`.

## Add one

1. Copy `_template.py` to `<id>.py` (e.g. `dropbox.py`).
2. Set `id` (never change it once shipped — users' settings store it),
   `title`, `token_url`, `scopes` (the narrowest scope that can upload), and
   the login flow:
   - device flow: set `device_code_url` (public client: no secret, no
     redirect URI — see `google.py`),
   - web-server flow: set `auth_url` (uses the inherited `authorization_url`
     / `exchange_code`, with a client secret).
3. Implement `upload_file()`: refresh with `self.fresh_credentials(...)`,
   upload `path` as `name`, delete older files starting with `name_prefix`
   keeping only the newest `keep`, return `{"id": ..., "name": name, "pruned": n}`.
4. Set `BUILTIN_CLIENT_ID` only if you have a shared public client ID; else
   leave `""` and users paste their own. A client ID is a public identifier,
   but never put a client secret in a provider file: for a web-server flow
   the secret comes from the server environment (`MACENC_GOOGLE_CLIENT_SECRET`)
   or the Settings field, so users just sign in.

Call HTTP through the module (`cloud_backup._http_json(...)`), not a
from-imported name, so a single patch in tests covers every provider.

A provider file that fails to load is skipped and recorded in
`cloud_backup.PROVIDER_ERRORS` instead of stopping macenc. The release
tarball ships this whole folder (`make-release.sh`).
