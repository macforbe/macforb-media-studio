#!/bin/bash
# Stop and remove macenc's services and the 'mediaenc' command. Your files, settings,
# history and the encoded movies are kept; delete this folder yourself to remove everything.
set -uo pipefail
APP=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)
UNIT_DIR=${MACENC_UNIT_DIR:-$HOME/.config/systemd/user}
BIN_DIR=${MACENC_BIN_DIR:-$HOME/.local/bin}
read -rp "Stop macenc and remove its services? Running encodes are discarded. [y/N] " a
[ "$a" = y ] || [ "$a" = Y ] || exit 0
units=$(python3 -I -c "import sys; sys.path.insert(0, '$APP'); import macenc_core as c; print(' '.join(w['unit'] for w in c.workers().values()))" 2>/dev/null)
for u in $units macenc-web.service media-encode-scan.timer media-encode-scan.service; do
  systemctl --user disable --now "$u" >/dev/null 2>&1 && echo "stopped $u"
done
for tpl in "$APP"/systemd/*.in; do rm -f "$UNIT_DIR/$(basename "$tpl" .in)"; done
[ "$(readlink -f "$BIN_DIR/mediaenc")" = "$APP/mediaenc" ] && rm -f "$BIN_DIR/mediaenc"
systemctl --user daemon-reload
DATA=$(python3 -I "$APP/macenc_core.py" data-dir 2>/dev/null || echo "$APP")
echo "Removed. Your settings and data are still in $DATA (and the program in $APP)."
