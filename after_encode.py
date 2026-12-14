#!/usr/bin/env python3
"""Run by encode.sh after a file has been replaced (since 1.20.0). Prints log lines.

  - Radarr/Sonarr: add the "macenc-encoded" tag to the movie/show (Settings → Radarr/Sonarr)
  - Bazarr: re-check the subtitles against the new file (Settings → Integrations → Bazarr)
(Plex's rescan and marker analysis are started by `macenc_core.py plex-refresh`.)

Usage: after_encode.py FINAL_PATH
"""
import os, sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import macenc_core as core  # noqa: E402
import arr_extras  # noqa: E402

path = sys.argv[1]
cfg = core.load_config()
if cfg["arr"].get("tag_encoded", True):
    for message in arr_extras.tag_encoded([path]):
        print(message)
message = arr_extras.tell_bazarr(path)
if message:
    print(message)
