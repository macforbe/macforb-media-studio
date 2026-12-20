"""Music (1.43.0): turn music files in your music folders into Opus, the same way the movies/TV encoder does.

Adds: the "Music" tab (web/features/music.html/.js/.css), its own music folders in Settings → Library,
its settings card (Integrations: Lidarr address, API key, quality preset), GET /api/music,
POST /api/music/test (Lidarr test) and a background job that queues new music files.

How it works
  - The hourly scan (and a job here) looks through the music folders for music files that are big
    enough to be worth re-encoding for the chosen preset, and queues them.
  - encode.sh re-encodes them: the whole file becomes one Opus audio stream (libopus, the preset's
    bitrate) in an .opus file. No video, no GPU: audio encoding is done by the CPU.
  - A file is queued only when re-encoding it actually saves something: its encoded size is
    estimated from its length and the preset's bitrate, and a file that would not get smaller
    (or smaller by a worthwhile amount) is left alone. An .opus we made is left alone too.
  - Lidarr is optional: when it's set up, the page shows whether it's reachable and lists its
    artists so you can check what it sees. Nothing is changed in Lidarr.

Presets (Settings → Integrations → Music) — the number is what a whole album would weigh:
  small     128k Opus, under ~72 MB    (for car/phone listening)
  balanced  192k Opus, under ~108 MB   (the default; transparent for most listeners)
  high      256k Opus, under ~144 MB   (the biggest, still much smaller than the original)
"""
import json, os, subprocess, time, urllib.error, urllib.parse, urllib.request

import macenc_core as core
from macenc_features import Feature


def lidarr_request(section, url_path):
    """GET <url><url_path> with the API key from section = {"lidarr_url", "api_key"}. JSON or raises."""
    base = (section.get("lidarr_url") or "").rstrip("/")
    key = section.get("api_key") or ""
    if not base or not key:
        raise ValueError("Lidarr isn't set up yet: enter its address and API key in Settings → Integrations → Music.")
    request = urllib.request.Request(f"{base}{url_path}", headers={"X-Api-Key": key})
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read())


def lidarr_status(cfg):
    """(ok: bool, message: str) for the page. Never raises."""
    section = cfg.get("music") or {}
    if not section.get("enabled", True):
        return False, "Music is switched off."
    if not section.get("lidarr_url") or not section.get("api_key"):
        return False, "Lidarr isn't set up (optional): add its address and API key in Settings → Integrations → Music."
    if not section.get("api_key"):
        return False, "Lidarr needs its API key (Settings → Integrations → Music)."
    try:
        artists = lidarr_request(section, "/api/v1/artist")
    except urllib.error.HTTPError as error:
        if error.code in (401, 403):
            return False, "Lidarr didn't accept the API key (Settings → General → API Key in Lidarr)."
        return False, f"Lidarr answered an error: {error.code}"
    except Exception:
        return False, "Lidarr isn't reachable."
    return True, f"Connected to Lidarr ({len(artists)} artists)."


def lidarr_artists(cfg, search=""):
    """Up to 200 artists from Lidarr, for the page to show what it sees. Read only."""
    artists = lidarr_request(cfg.get("music") or {}, "/api/v1/artist")
    if search:
        needle = search.lower()
        artists = [a for a in artists if needle in (a.get("title") or "").lower()]
    return [{"id": a.get("id"), "name": a.get("title"), "path": a.get("path"),
             "monitored": a.get("monitored"), "album_count": len(a.get("statistics", {}).get("albums") or [])}
            for a in artists[:200]]


# ------------------------------------------------------------- scanning ---
def preset_name(cfg):
    """Which preset is chosen: "small", "balanced" or "high" (used for the size thresholds)."""
    name = (cfg.get("music") or {}).get("preset", "balanced")
    return name if name in core.MUSIC_TARGET_BYTES else "balanced"


def audio_bitrate(path):
    """The file's own audio bitrate in kbps (0 when it can't be read), so a file that is already
    lossy is not re-encoded for a saving it cannot have."""
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0",
                              "-show_entries", "stream=bit_rate", "-of", "csv=p=0", path],
                             capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL).stdout.strip()
        return int(out) // 1000 if out.isdigit() else 0
    except (OSError, subprocess.SubprocessError, ValueError):
        return 0


def estimate_encoded_size(path, size, bitrate):
    """What this file would weigh as Opus at `bitrate`, in bytes — without encoding it.

    `bitrate` is the preset's string, e.g. "192k". Opus is close to constant bitrate for music, so a
    whole track is about its bitrate times its length, and that length is read from the file. When
    the length can't be read the file's own bitrate stands in: a file already at or under the
    target bitrate cannot get much smaller, so it is left alone."""
    length = audio_length_seconds(path)
    kbps = bitrate_kbps(bitrate)
    if length and kbps:
        return kbps * 1000 // 8 * length
    own = audio_bitrate(path)
    if not kbps or not own:
        return size                       # nothing to go on: leave it alone rather than guess
    return size if own <= kbps else size * kbps // own


def bitrate_kbps(bitrate):
    """A preset's bitrate as a whole number of kbps: "192k" -> 192, "192" -> 192, anything else -> 0."""
    digits = "".join(ch for ch in str(bitrate) if ch.isdigit())
    return int(digits) if digits else 0


def audio_length_seconds(path):
    """Length of the first audio stream in seconds, or 0 when it can't be read."""
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0",
                              "-show_entries", "stream=duration", "-of", "csv=p=0", path],
                             capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL).stdout.strip()
        return float(out) if out and out != "N/A" else 0.0
    except (OSError, subprocess.SubprocessError, ValueError):
        return 0.0


def scan_music_folders(cfg, report=lambda s: None):
    """Walk the music folders; queue every music file big enough for the chosen preset.

    A file is skipped when it was already encoded by us, was already judged too small, is already
    queued, is being encoded right now, is "Never encode", is already a small Opus file, or is
    smaller than MUSIC_MIN_ENCODE_BYTES (an .opus that size is fine as it is). Returns a summary dict.

    What makes a file worth encoding is the SAVING, not its size: a 200 MB FLAC already encoded to
    Opus only saves a few MB, while a 200 MB FLAC of 320 kbps MP3 or a WAV saves far more. So the
    decision is "estimate the encoded size and skip it unless it saves enough", and the file's own
    codec says which estimate to use (features/music.py estimate_encoded_size).
    """
    scan_status()["running"] = True
    summary = {"folders": core.watch_folders(cfg, ("music",)), "found": 0, "queued": 0,
               "already": 0, "small": 0, "started": time.time()}
    bitrate, min_saving, container = core.music_preset(cfg)
    done, skipped = core.read_done(), core.read_skipped()
    queued = {item["file"] for item in core.queue_items()}
    claimed = core.claimed_paths()
    con = core.db()
    try:
        import macenc_features  # (the queue insert itself needs no feature code)
        for i, path in enumerate(core.video_files(summary["folders"], music=True), 1):
            summary["found"] = i
            if i % 50 == 0:
                report(dict(summary))
            if not core.MUSIC_EXT.search(path):
                continue                      # a video file that happens to sit in a music folder
            if core.excluded(path, cfg):
                continue                      # a feature's "never encode"
            if path in done or path in skipped or path in queued or path in claimed:
                summary["already"] += 1
                continue
            try:
                size = os.stat(path).st_size
            except OSError:
                continue
            # An .opus file is already our format, so there is nothing to gain: leave it alone.
            if os.path.splitext(path)[1].lower() == ".opus":
                summary["already"] += 1
                continue
            # What the file would weigh as Opus is compared with the file itself: the preset's
            # number is the size a whole album would reach, so it is the size we aim for, and a file
            # already at or under it is as small as this preset makes it and is left alone.
            # (1.43.0 compared the file's own size to the number instead, which is why a 96 MB FLAC
            # was called "already small" against a 108 MB balanced target and never queued.)
            if size < core.MUSIC_MIN_ENCODE_BYTES:
                summary["small"] += 1
                continue                      # too small for Opus to save anything worth the CPU
            # min_saving is the smallest share of the file we want to win. A file whose Opus size is
            # already close to its own size has nothing left to give, so it is left alone.
            if estimate_encoded_size(path, size, bitrate) >= size * (100 - min_saving) / 100:
                summary["already"] += 1
                continue                      # not enough saving left for the CPU to be worth it
            if core.add_to_queue(con, path, "music"):
                con.commit()            # save as we go: a crash keeps what was already queued
                summary["queued"] += 1
    finally:
        con.close()
    summary["finished"] = time.time()
    scan_status()["running"] = False
    core.log_line(f"MUSIC scan: {summary['queued']} new of {summary['found']} music files "
                  f"({summary['small']} already small, {summary['already']} done/queued), preset {bitrate}")
    return summary


def music_status(cfg):
    """Numbers for the Music tab: totals for the library, counts of what was queued/encoded,
    and the size the whole library would be at the chosen preset (an estimate)."""
    folders = core.watch_folders(cfg, ("music",))
    bitrate, min_saving, container = core.music_preset(cfg)
    done = core.read_done()
    queued_music = [item for item in core.queue_items() if core.MUSIC_EXT.search(item["file"])]
    total_files = total_bytes = 0
    for path in core.video_files(folders, music=True):
        if not core.MUSIC_EXT.search(path):
            continue
        try:
            info = os.stat(path)
        except OSError:
            continue
        total_files += 1
        total_bytes += info.st_size
    encoded = {path: (before, after) for path, (before, after) in done.items()
               if core.MUSIC_EXT.search(path) and any(path.startswith(f + "/") for f in folders)}
    saved = sum(before - after for before, after in encoded.values())
    return {"folders": folders, "files": total_files, "bytes": total_bytes,
            "preset": {"bitrate": bitrate, "min_saving": min_saving, "container": container,
                       "chosen": (cfg.get("music") or {}).get("preset", "balanced")},
            "encoded": len(encoded), "saved": saved, "queued": len(queued_music)}


def every_ten_minutes():
    """Background job: keep the music backlog up to date as new music comes in."""
    cfg = core.load_config()
    if not (cfg.get("music") or {}).get("enabled", True):
        return
    if not core.watch_folders(cfg, ("music",)) or _scan["running"]:
        return
    scan_music_folders(cfg)


# --------------------------------------------------------------- routes ---
_scan = {"running": False}


def scan_status():
    """Whether a music scan is running (shared by the background job and the button)."""
    return _scan


def api_music_scan(body):
    """POST /api/music/scan → run the music scan now (like "Scan now" on the dashboard)."""
    cfg = core.load_config()
    if not (cfg.get("music") or {}).get("enabled", True):
        raise ValueError("Music is switched off (Requirements → Music).")
    folders = core.watch_folders(cfg, ("music",))
    if not folders:
        raise ValueError("Add a music folder first (Music page or Settings → Folders).")
    if _scan["running"]:
        raise ValueError("A music scan is already running.")
    _scan["running"] = True
    try:
        summary = scan_music_folders(cfg)
    finally:
        _scan["running"] = False
    return {"message": (f"Music scan done: {summary['queued']} new to encode of {summary['found']} "
                        f"music files ({summary['small']} already small, {summary['already']} done/queued).")}


def api_music(query):
    """GET /api/music → JSON for the Music tab. ?lidarr=1 also lists Lidarr's artists."""
    import macenc_core as core
    cfg = core.load_config()
    result = music_status(cfg)
    result["lidarr"], result["lidarr_message"] = lidarr_status(cfg)
    if query.get("lidarr") and result["lidarr"]:
        result["artists"] = lidarr_artists(cfg, (query.get("q") or [""])[0])
    return result


def test_lidarr(body):
    """POST /api/music/test → check the saved Lidarr address and key now."""
    cfg = core.load_config()
    section = dict(cfg.get("music") or {})
    url = (body.get("lidarr_url") or section.get("lidarr_url") or "").strip().rstrip("/")
    key = (body.get("api_key") or section.get("api_key") or "").strip()
    if not url or not key:
        raise ValueError("Enter both the Lidarr address and its API key first.")
    section["lidarr_url"], section["api_key"] = url, key
    try:
        artists = lidarr_request(section, "/api/v1/artist")
    except urllib.error.HTTPError as error:
        if error.code in (401, 403):
            raise ValueError("Lidarr didn't accept that key. Copy it from Lidarr → Settings → General → API Key.")
        raise ValueError(f"Lidarr answered an error ({error.code}).")
    except Exception:
        raise ValueError("Lidarr isn't reachable at that address.")
    # remember it so the Music page shows the connection (the key only when a new one was given)
    section = cfg.setdefault("music", {})
    section["lidarr_url"], section["lidarr_tested"] = url, time.time()
    if (body.get("api_key") or "").strip():
        section["api_key"] = (body.get("api_key") or "").strip()
    core.save_config(cfg)
    return {"message": f"Connected to Lidarr — {len(artists)} artists. Settings saved."}


def validate(section, cfg):
    if section.get("enabled", True) and section.get("lidarr_url") and not section.get("api_key"):
        raise ValueError("Music: you gave a Lidarr address but no API key — paste both, or clear the address.")


def toggle(turn_on):
    """The switch on the Requirements page."""
    import macenc_core as core
    cfg = core.load_config()
    cfg.setdefault("music", {})["enabled"] = bool(turn_on)
    core.save_config(cfg)
    return ("Music encoding on: new music files are queued to Opus automatically." if turn_on
            else "Music encoding off: nothing new is queued.")


FEATURE = Feature(
    name="music", title="Music",
    description=("Re-encode the music in your music folders to Opus so it takes far less space and still "
                 "sounds the same. Pick the quality preset; the encoder runs on this PC's CPU "
                 "(there's no GPU audio encoder). Lidarr is optional."),
    settings="music",
    defaults={"enabled": True, "preset": "balanced", "lidarr_url": "http://192.168.1.36:8686", "api_key": ""},
    fields=[
        {"key": "enabled", "label": "Encode music", "type": "bool", "switch": True,
         "on": "On — new music files are queued automatically", "off": "Off — nothing new is queued"},
        {"key": "preset", "label": "Quality preset", "type": "select",
         "options": [["small", "Small — 128k, much smaller (great on the go)"],
                     ["balanced", "Balanced — 192k, recommended (transparent for most)"],
                     ["high", "High — 256k, biggest, best fidelity"]],
         "help": "All three use Opus, the best sound at a given size. Balanced is the best size for the quality."},
        {"key": "lidarr_url", "label": "Lidarr address", "type": "url", "placeholder": "http://192.168.1.36:8686",
         "help": "Optional. The address of Lidarr on your network."},
        {"key": "api_key", "label": "Lidarr API key", "type": "secret",
         "help": "Optional. Lidarr → Settings → General → API Key. Used read-only: the page only asks Lidarr what it sees."},
    ],
    settings_page="integrations",
    validate=validate,
    get={"/api/music": api_music},
    post={"/api/music/scan": api_music_scan, "/api/music/test": test_lidarr},
    tab={"label": "Music", "after": "tabTv"},
    jobs=[{"name": "scan", "every": 600, "run": every_ten_minutes}],
    toggle=toggle,
)
