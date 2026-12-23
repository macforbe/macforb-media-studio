#!/bin/bash
# Build dist/macenc-<version>.tar.gz with the program files only: no settings, passwords,
# keys, logins, queue, history or logs from this install. Share that file, not this folder.
set -euo pipefail
APP=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)
VER=$(python3 -I -c "import sys; sys.path.insert(0, '$APP'); import macenc_core; print(macenc_core.VERSION)")
FILES=(README.md LICENSE CHANGELOG.md AGENTS.md install.sh uninstall.sh make-release.sh encode.sh mediaenc arr-hook.sh
       macenc_core.py macenc_power.py macenc_ai.py macenc_library.py macenc_requirements.py macenc_security.py check.py streams.py media_report.py arr_notify.py arr_upgrades.py arr_popularity.py
       arr_extras.py audio_shrink.py music_library.py quality_check.py macenc_guard.py macenc_stats.py macenc_backup.py after_encode.py macenc_guides.py macenc_features.py macenc_doctor.py macenc_move_data.py cloud_backup.py
       web/macenc_web.py web/index.html web/app-head.js web/app.js web/app.css systemd/macenc-web.service.in systemd/media-encode@.service.in
       web/brand/icon.svg web/brand/favicon.svg web/brand/logo.svg web/brand/logo-on-light.svg
       web/brand/icon-180.png web/brand/icon-512.png
       systemd/media-encode-scan.service.in systemd/media-encode-scan.timer.in)
# features/ and web/features/ go in whole (one file per feature, see features/README.md), never backups
while IFS= read -r f; do FILES+=("$f"); done < <(cd "$APP" && ls -1 features/*.py features/README.md web/features/*.html web/features/*.js web/features/*.css 2>/dev/null)
# cloud_providers/ goes in whole too (one file per cloud service, see cloud_providers/README.md)
while IFS= read -r f; do FILES+=("$f"); done < <(cd "$APP" && ls -1 cloud_providers/*.py cloud_providers/README.md 2>/dev/null)
STAGE=$(mktemp -d); trap 'rm -rf "$STAGE"' EXIT
mkdir -p "$STAGE/macenc"
for f in "${FILES[@]}"; do install -D -m "$(stat -c %a "$APP/$f")" "$APP/$f" "$STAGE/macenc/$f"; done
# nothing personal may slip in
if grep -rlE 'BEGIN OPENSSH ''PRIVATE KEY|"hash": "''[A-Za-z0-9+]' "$STAGE/macenc" >/dev/null; then echo "secret found, aborting"; exit 1; fi
mkdir -p "$APP/dist"
tar -C "$STAGE" -czf "$APP/dist/macenc-$VER.tar.gz" macenc
echo "$APP/dist/macenc-$VER.tar.gz ($(du -h "$APP/dist/macenc-$VER.tar.gz" | cut -f1), ${#FILES[@]} files)"
