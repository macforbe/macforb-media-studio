#!/bin/sh
# Radarr / Sonarr "Custom Script" connection → queues new imports for mediaenc.
#
# Setup (when the arr stack is built):
#   1. In the radarr/sonarr compose service add these volumes:
#        - <macenc folder>/queue:/transcode-queue
#        - <macenc folder>/arr-hook.sh:/scripts/arr-hook.sh:ro
#   2. Settings → Connect → + → Custom Script, path /scripts/arr-hook.sh,
#      triggers: On File Import + On File Upgrade.
#   3. Put the container's library paths in <macenc folder>/pathmap.conf
#      (e.g. /movies=/mnt/extmovies/radarr) so mediaenc can find the files.
#
# Works with plain sh (no bash needed inside the container).
Q=/transcode-queue
[ -d "$Q" ] || Q="$(dirname "$(readlink -f "$0")")/queue"   # also works if run on the host

EVENT="${radarr_eventtype:-${sonarr_eventtype:-}}"
[ "$EVENT" = "Test" ] && { echo "mediaenc hook OK, queue: $Q"; exit 0; }
[ "$EVENT" = "Download" ] || exit 0                  # Download = import/upgrade

# Radarr gives one file; Sonarr gives one or more (season packs: '|' separated)
PATHS="${radarr_moviefile_path:-${sonarr_episodefile_paths:-${sonarr_episodefile_path:-}}}"
[ -n "$PATHS" ] || exit 0

f="$Q/arr-$(date +%s)-$$"
printf '%s\n' "$PATHS" | tr '|' '\n' > "$f.tmp" && mv "$f.tmp" "$f"
exit 0
