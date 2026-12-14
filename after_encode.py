#!/usr/bin/env python3
"""Run by encode.sh after a file has been replaced (since 1.20.0). Prints log lines.

  - Radarr/Sonarr: add the "macenc-encoded" tag to the movie/show (Settings → Radarr/Sonarr)
  - every feature's after_encode hook (features/, e.g. Bazarr re-checks the subtitles)
(Plex's rescan and marker analysis are started by `macenc_core.py plex-refresh`.)

Usage: after_encode.py FINAL_PATH
"""
import os, sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import macenc_core as core  # noqa: E402
import arr_extras  # noqa: E402
import macenc_features  # noqa: E402

path = sys.argv[1]
cfg = core.load_config()
if cfg["arr"].get("tag_encoded", True):
    for message in arr_extras.tag_encoded([path]):
        print(message)
for feature_name, lines in macenc_features.run_hook("after_encode", path, cfg):
    for line in ([lines] if isinstance(lines, str) else lines or []):
        print(line)
