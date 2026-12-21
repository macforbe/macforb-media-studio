#!/usr/bin/env python3
"""Decide whether a video file is worth re-encoding.

Prints  "RES<TAB>HDR<TAB>BITRATE_KBPS"   if it should be encoded,
or      "AUDIO<TAB>RES<TAB>HDR<TAB>KBPS" (only when called with --audio-ok) if only its audio should be shrunk,
or      "SKIP<TAB><reason>"              if not.
Same rules used to build candidates.tsv:
  - skip SD, AV1, Dolby Vision
  - skip theater recordings (CAM, telesync, telecine, workprint): not worth GPU time, a
    proper copy will replace them
  - encode only if bitrate > (skip threshold, Settings → Encoding; default 1.4) x the target
"""
import json, os, re, subprocess, sys, time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

# Release words for copies filmed or captured in a cinema. They only count when they come after
# the year, so a film called "Cam (2018)" or "TC 2000 (1993)" is not mistaken for one.
THEATER_WORDS = r"(?:hd|hq)?cam(?:rip)?|(?:hd)?ts(?:rip)?|telesync|pdvd|predvd(?:rip)?|(?:hd)?tc|telecine|workprint"
THEATER_NAME = re.compile(r"\b(?:19|20)\d\d\b.*?[ ._\-\[(](?:" + THEATER_WORDS + r")(?=[ ._\-\])]|$)", re.I)
THEATER_QUALITIES = {"CAM", "TELESYNC", "TELECINE", "WORKPRINT"}     # Radarr's names for them
RADARR_CACHE_SECONDS = 600


def looks_like_theater_name(name):
    """True if a file or folder name (or Radarr's release name) says CAM / TS / TC."""
    name = re.sub(r"\.(mkv|mp4|m4v|avi|ts|m2ts|mov|wmv)$", "", name or "", flags=re.I)   # ".ts" is a file type, not telesync
    return bool(THEATER_NAME.search(name))


def radarr_files():
    """{path inside Radarr's container: (quality name, release name)} for every movie file.
    Radarr renames files to "Title (Year).mkv", which hides the release words, so we ask it.
    Kept in cache/radarr-files.json for 10 minutes so a full rescan asks Radarr only once."""
    import macenc_core, arr_notify
    cache_file = macenc_core.CACHE / "radarr-files.json"
    try:
        if time.time() - cache_file.stat().st_mtime < RADARR_CACHE_SECONDS:
            return json.loads(cache_file.read_text())
    except (OSError, ValueError):
        pass
    cfg = macenc_core.load_config()
    key, url = arr_notify.api_key(cfg, "radarr"), cfg["arr"]["radarr"]["url"]
    if not key or not url:
        return {}
    files = {}
    for movie in arr_notify.call(url, key, "movie"):
        movie_file = movie.get("movieFile") or {}
        if movie_file.get("path"):
            quality = ((movie_file.get("quality") or {}).get("quality") or {}).get("name", "")
            release = movie_file.get("sceneName") or os.path.basename(movie_file.get("originalFilePath") or "")
            files[movie_file["path"]] = (quality, release)
    cache_file.parent.mkdir(exist_ok=True)
    temporary = cache_file.with_suffix(".tmp")
    temporary.write_text(json.dumps(files))
    temporary.replace(cache_file)
    return files


def theater_copy_reason(path):
    """Why this file looks like a cinema recording, or None."""
    for name in (os.path.basename(path), os.path.basename(os.path.dirname(path))):
        if looks_like_theater_name(name):
            return f"theater recording (name: {name})"
    try:
        import arr_notify
        quality, release = radarr_files().get(arr_notify.to_container(path), ("", ""))
    except Exception:
        return None                     # Radarr not reachable: judge by the name only
    if quality.upper() in THEATER_QUALITIES:
        return f"theater recording (Radarr: {quality})"
    if looks_like_theater_name(release):
        return f"theater recording (Radarr release: {release})"
    return None


video_file = sys.argv[1]
theater_reason = theater_copy_reason(video_file)
if theater_reason:
    print(f"SKIP\t{theater_reason}"); sys.exit()
try:
    info = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", video_file],
        capture_output=True, text=True, check=True, timeout=120).stdout)
except Exception:
    print("SKIP\tprobe failed"); sys.exit()

video = next((stream for stream in info.get("streams", []) if stream.get("codec_type") == "video"
          and not stream.get("disposition", {}).get("attached_pic")), None)
if not video:
    print("SKIP\tno video"); sys.exit()

width = int(video.get("width", 0))
resolution = "4K" if width >= 3000 else "1080p" if width >= 1700 else "720p" if width >= 1100 else "SD"
transfer = video.get("color_transfer", "")
hdr = "HDR" if transfer in ("smpte2084", "arib-std-b67") else "SDR"
dolby_vision = any("dovi" in str(side_data).lower() or "dolby vision" in str(side_data).lower()
         for side_data in video.get("side_data_list", []))
bitrate_kbps = int(info.get("format", {}).get("bit_rate", 0) or 0) // 1000

if resolution == "SD":
    print("SKIP\tSD"); sys.exit()
if video.get("codec_name") == "av1":
    print("SKIP\talready AV1"); sys.exit()
if dolby_vision:
    print("SKIP\tdolby vision"); sys.exit()

try:   # Settings → Encoding → skip threshold
    import macenc_core
    ratio = float(macenc_core.config_for(video_file)["encode"]["skip_ratio"])   # a TV episode may have its own
except Exception:
    ratio = 1.4
target = {"4K": 10000 if hdr == "HDR" else 8000, "1080p": 3500, "720p": 2000}[resolution]
if bitrate_kbps < target * ratio:
    # The video is already small. encode.sh 1.20.0+ asks with --audio-ok: then a file with HEVC video
    # and big lossless audio gets "AUDIO..." instead, and only its audio is shrunk (audio_shrink.py).
    if "--audio-ok" in sys.argv[2:]:
        try:
            import audio_shrink
            if audio_shrink.worth_it(video_file, info):
                print(f"AUDIO\t{resolution}\t{hdr}\t{bitrate_kbps}"); sys.exit()
        except Exception:
            pass
    print(f"SKIP\talready small ({bitrate_kbps} kbps)"); sys.exit()
print(f"{resolution}\t{hdr}\t{bitrate_kbps}")
