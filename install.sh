#!/bin/bash
# macenc installer: run it as your normal user (not root) from the unpacked or cloned macenc folder.
# It installs macenc for that user only (systemd user services, ~/.local/bin/mediaenc); no root needed.
# macenc © 2026 Macforb Studio AI Development, free under the MIT License (see LICENSE).
#   ./install.sh               check requirements, install the services, start the dashboard
#   ./install.sh --port 8095   choose the dashboard port (default 8095)
#   ./install.sh --check       only check the requirements
#   ./install.sh --no-start    install but don't start anything
#   ./install.sh --data DIR    keep settings and data in DIR (default: ~/.local/share/macenc for a new install;
#                              an install whose program folder already holds config.json keeps using it)
# Safe to run again after an update. Undo with ./uninstall.sh (your data is kept).
set -euo pipefail
APP=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)
UNIT_DIR=${MACENC_UNIT_DIR:-$HOME/.config/systemd/user}
BIN_DIR=${MACENC_BIN_DIR:-$HOME/.local/bin}
PORT=""; CHECK_ONLY=0; START=1
while [ $# -gt 0 ]; do
  case "$1" in
    --port) PORT="$2"; shift 2 ;;
    --check) CHECK_ONLY=1; shift ;;
    --no-start) START=0; shift ;;
    --data) export MACENC_DATA="$2"; shift 2 ;;
    -h|--help) sed -n 2,7p "$0"; exit 0 ;;
    *) echo "unknown option: $1"; exit 1 ;;
  esac
done
[ "$(id -u)" != 0 ] || { echo "Run this as your normal user, not root (the services run as your user)."; exit 1; }

ok()   { printf '  \e[32m✓\e[0m %s\n' "$*"; }
warn() { printf '  \e[33m!\e[0m %s\n' "$*"; }
bad()  { printf '  \e[31m✗\e[0m %s\n' "$*"; FAILED=1; }
FAILED=0
echo "Checking requirements…"
PY=$(command -v python3 || true)
if [ -n "$PY" ] && "$PY" -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then ok "Python $("$PY" -c 'import platform; print(platform.python_version())')"
else bad "Python 3.10 or newer (sudo apt install python3)"; fi
for c in ffmpeg ffprobe; do command -v $c >/dev/null && ok "$c" || bad "$c (sudo apt install ffmpeg)"; done
if command -v ffmpeg >/dev/null && [ "$(ffmpeg -hide_banner -encoders 2>/dev/null | grep -c hevc_nvenc)" -gt 0 ]; then ok "ffmpeg has the NVIDIA HEVC encoder (hevc_nvenc)"
else bad "ffmpeg without hevc_nvenc: install an ffmpeg build with NVENC (Ubuntu/Debian's ffmpeg has it)"; fi
if command -v nvidia-smi >/dev/null && nvidia-smi -L >/dev/null 2>&1; then ok "NVIDIA driver: $(nvidia-smi -L | sed 's/ (UUID.*//' | paste -sd, -)"
else warn "no NVIDIA GPU here (fine if every GPU you use is on another machine)"; fi
systemctl --user show-environment >/dev/null 2>&1 && ok "systemd user services" || bad "systemd user services (needed to run the dashboard and the GPU workers)"
for c in ssh ssh-keygen ssh-copy-id; do command -v $c >/dev/null || warn "$c missing: only needed for GPUs on other machines (sudo apt install openssh-client)"; done
command -v pdftotext >/dev/null || warn "pdftotext missing: optional, lets the AI helper read PDF rate sheets (sudo apt install poppler-utils)"
[ "$FAILED" = 0 ] || { echo; echo "Fix the ✗ items above, then run ./install.sh again."; exit 1; }
[ "$CHECK_ONLY" = 1 ] && { echo "All required pieces are there."; exit 0; }

echo "Installing from $APP…"
# The settings and data folder (the same rules as macenc_core.find_data_folder). Remembered in
# <program folder>/data-folder, so every part of macenc finds it without settings.
if [ -n "${MACENC_DATA:-}" ]; then DATA=$(realpath -m -- "$MACENC_DATA")
elif [ -s "$APP/data-folder" ]; then DATA=$(head -1 "$APP/data-folder")
elif [ -f "$APP/config.json" ] || [ -f "$APP/macenc.db" ]; then DATA=$APP
else DATA=${XDG_DATA_HOME:-$HOME/.local/share}/macenc; fi
[ "$DATA" = "$APP" ] || printf '%s\n' "$DATA" > "$APP/data-folder"
ok "settings and data: $DATA"
mkdir -p "$DATA/state" "$DATA/queue" "$DATA/tmp" "$DATA/web" "$UNIT_DIR" "$BIN_DIR"
mkdir -p -m 700 "$DATA/keys"
touch "$DATA/done.tsv" "$DATA/skipped.tsv" "$DATA/candidates.tsv"
chmod +x "$APP"/encode.sh "$APP"/mediaenc "$APP"/arr-hook.sh "$APP"/*.py "$APP"/install.sh "$APP"/uninstall.sh 2>/dev/null || true
[ -f "$DATA/pathmap.conf" ] || cat > "$DATA/pathmap.conf" <<'MAP'
# Paths Radarr/Sonarr see inside their containers = the same folder on this PC.
# Only needed if they run in Docker with different paths. Example:
# /movies=/mnt/media/movies
MAP
if [ -n "$PORT" ]; then
  "$PY" -I - "$APP" "$PORT" <<'PYCFG'
import sys; sys.path.insert(0, sys.argv[1]); import macenc_core as c
cfg = c.load_config(); cfg["web"]["port"] = int(sys.argv[2]); c.save_config(cfg)
PYCFG
fi
for tpl in "$APP"/systemd/*.in; do
  name=$(basename "$tpl" .in); dest="$UNIT_DIR/$name"
  new=$(sed -e "s#@APP@#$APP#g" -e "s#@PYTHON@#$PY#g" "$tpl")
  if [ -f "$dest" ] && [ "$(cat "$dest")" != "$new" ]; then cp -p "$dest" "$dest.bak-$(date +%F-%H%M%S)"; fi
  printf '%s\n' "$new" > "$dest"
  ok "service $name"
done
ln -sfn "$APP/mediaenc" "$BIN_DIR/mediaenc" && ok "command: mediaenc (in $BIN_DIR)"
case ":$PATH:" in *":$BIN_DIR:"*) ;; *) warn "$BIN_DIR is not on your PATH; add it to use 'mediaenc' from any folder" ;; esac

if [ -z "${MACENC_UNIT_DIR:-}" ]; then
  systemctl --user daemon-reload
  if [ "$START" = 1 ]; then
    systemctl --user enable media-encode-scan.timer >/dev/null 2>&1 && ok "hourly scan enabled"
    systemctl --user enable macenc-web.service >/dev/null 2>&1
    systemctl --user restart macenc-web.service && ok "dashboard started"
  fi
  if [ "$(loginctl show-user "$USER" -p Linger --value 2>/dev/null)" != yes ]; then
    warn "Services stop when you log out. To keep encoding while logged out, run once:  sudo loginctl enable-linger $USER"
  fi
fi
PORT_NOW=$("$PY" -I -c "import sys; sys.path.insert(0, '$APP'); import macenc_core as c; print(c.load_config()['web']['port'])")
IP=$(hostname -I 2>/dev/null | awk '{print $1}')
echo
echo "Done. Open http://${IP:-localhost}:$PORT_NOW from this PC or your home network."
echo "The first visit creates your login. Then: Settings → Watch folders, Machines & GPUs (tick a GPU), and press Start."
