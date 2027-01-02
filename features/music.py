"""Music (1.43.0): re-encode music files in your music folders to a smaller format, the same way the
movies/TV encoder does. Opus at 192k by default; the format and bitrate are yours to pick (1.44.0).

Adds: the "Music" tab (web/features/music.html/.js/.css), its own music folders in Settings → Library,
its settings cards (Settings → Encoding → Music: format, bitrate, sample rate, channels, FLAC level;
Settings → Integrations → Lidarr: address and API key), GET /api/music,
POST /api/music/test (Lidarr test) and a background job that queues new music files.

How it works
  - The hourly scan (and a job here) looks through the music folders for music files that are big
    enough to be worth re-encoding in the chosen format, and queues them.
  - encode.sh re-encodes them: the whole file becomes one audio stream in the chosen format at the
    chosen bitrate. No video, no GPU: audio encoding is done by the CPU.
  - A file is queued only when re-encoding it actually saves something: its encoded size is
    estimated from its length and the bitrate, and a file that would not get smaller (or smaller by
    a worthwhile amount) is left alone. Opus files, and files already in the chosen format, are left alone.
  - Lidarr is optional: when it's set up, the page shows whether it's reachable and lists its
    artists so you can check what it sees. Nothing is changed in Lidarr.

Format and bitrate (Settings → Encoding → Music, and the two menus on the Music tab):
  format   Opus (.opus, the default: best sound for the size), AAC (.m4a, plays almost everywhere),
           MP3 (.mp3, plays on everything) or FLAC (.flac, lossless: only shrinks WAV/AIFF, no bitrate)
  bitrate  64k to 320k; 192k is the default (transparent for most listeners in Opus)
  also     sample rate (keep / 44.1 / 48 kHz), channels (keep / stereo / mono), FLAC compression level 0-12
"""
import json, os, subprocess, time, urllib.error, urllib.parse, urllib.request

import macenc_core as core
from macenc_features import Feature


def lidarr_request(section, url_path):
    """GET <url><url_path> with the API key from section = {"lidarr_url", "api_key"}. JSON or raises."""
    base = (section.get("lidarr_url") or "").rstrip("/")
    key = section.get("api_key") or ""
    if not base or not key:
        raise ValueError("Lidarr isn't set up yet: enter its address and API key in Settings → Integrations → Lidarr.")
    request = urllib.request.Request(f"{base}{url_path}", headers={"X-Api-Key": key})
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read())


def lidarr_status(cfg):
    """(ok: bool, message: str) for the page. Never raises."""
    section = cfg.get("music") or {}
    if not section.get("enabled", True):
        return False, "Music is switched off."
    if not section.get("lidarr_url") or not section.get("api_key"):
        return False, "Lidarr isn't set up (optional): add its address and API key in Settings → Integrations → Lidarr."
    if not section.get("api_key"):
        return False, "Lidarr needs its API key (Settings → Integrations → Lidarr)."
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
def chosen_format(cfg):
    """The format chosen on Settings → Music: "opus" (the default), "aac", "mp3" or "flac"."""
    name = (cfg.get("music") or {}).get("format", "opus")
    return name if name in core.MUSIC_FORMATS else "opus"


def audio_codec(path):
    """The first audio stream's codec name ("aac", "alac", "flac"...), or "" when it can't be read."""
    try:
        return subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0",
                               "-show_entries", "stream=codec_name", "-of", "csv=p=0", path],
                              capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


# Uncompressed originals: the only files FLAC (lossless) makes much smaller, to about 60% of their size.
UNCOMPRESSED_EXTENSIONS = (".wav", ".aif", ".aiff")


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


def estimate_encoded_size(path, size, bitrate, music_format="opus"):
    """What this file would weigh in `music_format` at `bitrate`, in bytes — without encoding it.

    `bitrate` is the chosen string, e.g. "192k". Opus, AAC and MP3 are close to constant bitrate for
    music, so a whole track is about its bitrate times its length, and that length is read from the
    file. When the length can't be read the file's own bitrate stands in: a file already at or under
    the target bitrate cannot get much smaller, so it is left alone.
    FLAC is lossless and has no bitrate: an uncompressed WAV/AIFF shrinks to about 60%, anything else
    (already FLAC/ALAC, or a lossy MP3/AAC that FLAC would only make bigger) is left alone."""
    if core.MUSIC_FORMATS[music_format][2]:
        return size * 6 // 10 if path.lower().endswith(UNCOMPRESSED_EXTENSIONS) else size
    length = audio_length_seconds(path)
    kbps = bitrate_kbps(bitrate)
    if length and kbps:
        return kbps * 1000 // 8 * length
    own = audio_bitrate(path)
    if not kbps or not own:
        return size                       # nothing to go on: leave it alone rather than guess
    return size if own <= kbps else size * kbps // own


def bitrate_kbps(bitrate):
    """A bitrate as a whole number of kbps: "192k" -> 192, "192" -> 192, anything else -> 0."""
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


# Songs the scan decided to leave alone are remembered (1.70.2) until the file or the music settings change, so the
# scan every 10 minutes doesn't open them all again. They get a fresh look after a week, in case one couldn't be read.
JUDGED_DAYS = 7


def left_alone(con, settings):
    """{path: (size, mtime)} of the songs judged not worth encoding with these settings."""
    con.execute("CREATE TABLE IF NOT EXISTS music_judged (path TEXT PRIMARY KEY, size INTEGER, mtime REAL, settings TEXT, judged REAL)")
    con.execute("DELETE FROM music_judged WHERE settings<>? OR judged<?", (settings, time.time() - JUDGED_DAYS * 86400))
    con.commit()
    return {path: (size, mtime) for path, size, mtime in con.execute("SELECT path, size, mtime FROM music_judged")}


def scan_music_folders(cfg, report=lambda s: None):
    """Walk the music folders; queue every music file worth re-encoding in the chosen format.

    A file is skipped when it was already encoded by us, was already judged too small, is already
    queued, is being encoded right now, is "Never encode", is already Opus or already in the chosen
    format, or is smaller than MUSIC_MIN_ENCODE_BYTES. Returns a summary dict.

    What makes a file worth encoding is the SAVING, not its size: a 200 MB FLAC already encoded to
    Opus only saves a few MB, while a 200 MB FLAC of 320 kbps MP3 or a WAV saves far more. So the
    decision is "estimate the encoded size and skip it unless it saves enough", and the file's own
    codec says which estimate to use (features/music.py estimate_encoded_size).
    """
    summary = {"folders": core.watch_folders(cfg, ("music",)), "found": 0, "queued": 0,
               "already": 0, "small": 0, "started": time.time()}
    bitrate, min_saving, container, encoder = core.music_preset(cfg)
    music_format = chosen_format(cfg)
    done, skipped = core.read_done(), core.read_skipped()
    queued = {item["file"] for item in core.queue_items()}
    claimed = core.claimed_paths()
    con = core.db()
    new_judged = []

    def save_judged():                    # in small batches, so the database is never locked for long
        con.executemany("INSERT OR REPLACE INTO music_judged VALUES(?,?,?,?,?)", new_judged)
        con.commit()
        new_judged.clear()
    scan_status()["running"] = True
    try:
        settings = f"{music_format} {bitrate} {min_saving}"
        judged = left_alone(con, settings)
        for i, path in enumerate(core.video_files(summary["folders"], music=True), 1):
            summary["found"] = i
            if i % 50 == 0:
                report(dict(summary))
            if not core.MUSIC_EXT.search(path):
                continue                      # a video file that happens to sit in a music folder
            if path in done or path in skipped or path in queued or path in claimed:
                summary["already"] += 1
                continue
            try:
                info = os.stat(path)
            except OSError:
                continue
            size = info.st_size
            # The cheap checks come first: everything below this line that opens the file (ffprobe) takes
            # about 0.05 s, which was minutes of work per scan for a big library (1.70.2).
            extension = os.path.splitext(path)[1].lower()
            if extension != ".opus" and size < core.MUSIC_MIN_ENCODE_BYTES:
                summary["small"] += 1
                continue                      # too small to save anything worth the CPU
            if judged.get(path) == (size, info.st_mtime):
                summary["already"] += 1
                continue                      # left alone last time, and nothing changed since
            # Opus is already the most efficient format, so re-encoding one only loses sound; and a
            # file already in the chosen format has nothing to gain either. An .m4a may be lossless
            # ALAC rather than AAC, so its codec decides.
            if extension == ".opus" or (extension == "." + container and
                                        (container != "m4a" or audio_codec(path) == "aac")):
                summary["already"] += 1
                if extension != ".opus":      # Opus is known by its name alone: nothing to remember
                    new_judged.append((path, size, info.st_mtime, settings, time.time()))
                continue
            # What the file would weigh in the chosen format is compared with the file itself (below).
            # (1.43.0 compared the file's own size to a fixed target instead, which is why a 96 MB FLAC
            # was called "already small" against a 108 MB target and never queued.)
            # min_saving is the smallest share of the file we want to win. A file whose new size is
            # already close to its own size has nothing left to give, so it is left alone.
            if estimate_encoded_size(path, size, bitrate, music_format) >= size * (100 - min_saving) / 100:
                summary["already"] += 1
                new_judged.append((path, size, info.st_mtime, settings, time.time()))
                if len(new_judged) >= 50:
                    save_judged()
                continue                      # not enough saving left for the CPU to be worth it
            if core.excluded(path, cfg):
                continue                      # a feature's "never encode" (asked last: it may open the file)
            if core.add_to_queue(con, path, "music"):
                con.commit()            # save as we go: a crash keeps what was already queued
                summary["queued"] += 1
        save_judged()
    finally:
        con.close()
        scan_status()["running"] = False      # also after an error, or the scan would never run again
    summary["finished"] = time.time()
    core.log_line(f"MUSIC scan: {summary['queued']} new of {summary['found']} music files "
                  f"({summary['small']} already small, {summary['already']} done/queued), "
                  f"{music_format} {'lossless' if music_format == 'flac' else bitrate}")
    return summary


def music_status(cfg):
    """Numbers for the Music tab: totals for the library, counts of what was queued/encoded,
    and the chosen format and bitrate (with the choices, for the Music tab's two menus)."""
    folders = core.watch_folders(cfg, ("music",))
    bitrate, min_saving, container, encoder = core.music_preset(cfg)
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
            "music_format": {"format": chosen_format(cfg), "bitrate": bitrate, "min_saving": min_saving,
                             "container": container, "formats": FORMAT_OPTIONS, "bitrates": BITRATE_OPTIONS},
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
    """POST /api/music/scan → start the music scan now (like "Scan now" on the dashboard).
    It runs in the background (1.47.0): a big library takes minutes, and a request that waits that long
    is cut off by the browser or a proxy (Cloudflare gives up after 100 s), so the scan looked like it did
    nothing. The Music tab shows how far it is (GET /api/music → "scan")."""
    import threading
    cfg = core.load_config()
    if not (cfg.get("music") or {}).get("enabled", True):
        raise ValueError("Music is switched off (Requirements → Music).")
    folders = core.watch_folders(cfg, ("music",))
    if not folders:
        raise ValueError("Add a music folder first (Music page or Settings → Folders).")
    if _scan["running"]:
        raise ValueError("A music scan is already running.")
    _scan.update(running=True, progress=None, message="")

    def work():
        try:
            summary = scan_music_folders(cfg, report=lambda s: _scan.update(progress=s.get("found")))
            _scan["message"] = (f"Music scan done: {summary['queued']} new to encode of {summary['found']} "
                                f"music files ({summary['small']} already small, {summary['already']} done/queued).")
        except Exception as error:
            _scan["message"] = f"The music scan stopped: {error}"
        finally:
            _scan.update(running=False, finished=time.time())
            import music_library
            music_library.index(fresh=True)
    threading.Thread(target=work, daemon=True).start()
    return {"message": "Music scan started. The page shows when it's done."}


def api_music(query):
    """GET /api/music → JSON for the Music tab. ?lidarr=1 also lists Lidarr's artists."""
    import macenc_core as core
    cfg = core.load_config()
    result = music_status(cfg)
    result["lidarr"], result["lidarr_message"] = lidarr_status(cfg)
    result["scan"] = {k: _scan.get(k) for k in ("running", "progress", "message", "finished")}
    if query.get("lidarr") and result["lidarr"]:
        result["artists"] = lidarr_artists(cfg, (query.get("q") or [""])[0])
    return result


def api_library(query):
    """GET /api/music/library (1.47.0): the music folders as artists → albums → songs.
    No arguments: the artists (?q= filters by artist or album name). ?artist=: that artist's albums.
    ?artist=&album=: that album's songs. ?fresh=1 walks the folders again now."""
    import music_library
    first = lambda name: (query.get(name) or [""])[0]
    if first("fresh"):
        music_library.index(fresh=True)
    artist, album = first("artist"), first("album")
    if artist and album:
        return {"artist": artist, "album": album, "songs": music_library.songs_list(artist, album)}
    if artist:
        return {"artist": artist, "albums": music_library.albums_list(artist)}
    return {"artists": music_library.artists_list(first("q"))}


def api_art(query):
    """GET /api/music/art?artist=[&album=] → a small JPEG of the artist or album (1.47.0), 404 if none."""
    import music_library
    from macenc_features import Raw
    first = lambda name: (query.get(name) or [""])[0]
    picture = music_library.art_file(first("artist"), first("album") or None)
    if not picture:
        raise LookupError("No picture.")
    return Raw(picture.read_bytes(), "image/jpeg", [("Cache-Control", "private, max-age=86400")])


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
    return ("Music encoding on: new music files are queued automatically." if turn_on
            else "Music encoding off: nothing new is queued.")


# The choices in the two menus (Settings card and Music tab). Opus at 192k is the default.
FORMAT_OPTIONS = [["opus", "Opus (.opus) — best sound for the size (recommended)"],
                  ["aac", "AAC (.m4a) — plays almost everywhere, Apple devices and cars too"],
                  ["mp3", "MP3 (.mp3) — plays on everything, bigger for the same sound"],
                  ["flac", "FLAC (.flac) — lossless; only shrinks WAV/AIFF, bitrate not used"]]
BITRATE_OPTIONS = [["64k", "64 kbps — tiny, fine for speech and audiobooks"],
                   ["96k", "96 kbps — smallest for music, fine on the go"],
                   ["128k", "128 kbps — small, good on a phone or in the car"],
                   ["160k", "160 kbps — very good"],
                   ["192k", "192 kbps — recommended (transparent for most in Opus)"],
                   ["224k", "224 kbps — between the two"],
                   ["256k", "256 kbps — high (a safe choice for AAC)"],
                   ["320k", "320 kbps — highest (the top for MP3)"]]
SAMPLE_RATE_OPTIONS = [["keep", "Keep the original (recommended)"],
                       ["44100", "44.1 kHz — CD (Opus always uses 48 kHz)"],
                       ["48000", "48 kHz"]]
CHANNEL_OPTIONS = [["keep", "Keep the original (recommended)"],
                   ["stereo", "Stereo — mix surround music down to two speakers"],
                   ["mono", "Mono — one channel (talk, old recordings)"]]
FLAC_LEVEL_OPTIONS = [[str(level), f"{level}" + {0: " — fastest, biggest", 5: " — FLAC's normal",
                                                  8: " — best standard (recommended)", 12: " — smallest, slowest"}.get(level, "")]
                      for level in range(13)]


FEATURE = Feature(
    name="music", title="Music",
    description=("Re-encode the music in your music folders so it takes far less space and still sounds the "
                 "same. Pick the format and bitrate (Opus at 192k by default); the encoder runs on this PC's CPU "
                 "(there's no GPU audio encoder). Lidarr is optional."),
    settings="music",
    defaults={"enabled": True, "format": "opus", "bitrate": "192k", "sample_rate": "keep", "channels": "keep",
              "flac_level": "8", "art_online": True, "lidarr_url": "", "api_key": ""},
    fields=[
        {"key": "enabled", "label": "Encode music", "type": "bool", "switch": True,
         "on": "On — new music files are queued automatically", "off": "Off — nothing new is queued"},
        {"key": "format", "label": "Format", "type": "select", "options": FORMAT_OPTIONS,
         "help": "Opus is the best sound for the size; AAC or MP3 if a player can't play Opus. Change it any time: "
                 "new encodes use it, files already encoded stay as they are."},
        {"key": "bitrate", "label": "Bitrate", "type": "select", "options": BITRATE_OPTIONS,
         "help": "Higher sounds closer to the original and takes more space. 192k is the default. Not used for FLAC."},
        {"key": "sample_rate", "label": "Sample rate", "type": "select", "options": SAMPLE_RATE_OPTIONS,
         "help": "Keep it unless a player needs one rate. 96 kHz hi-res files gain nothing you can hear from their extra rate."},
        {"key": "channels", "label": "Channels", "type": "select", "options": CHANNEL_OPTIONS,
         "help": "Keep it for most music. Stereo turns surround albums into two-speaker sound."},
        {"key": "flac_level", "label": "FLAC compression level", "type": "select", "options": FLAC_LEVEL_OPTIONS,
         "help": "Only for FLAC. Every level sounds exactly the same (it's lossless); higher is a little smaller and slower to encode."},
        {"key": "art_online", "label": "Look up missing album covers online", "type": "bool",
         "on": "On — covers not in the folder, Lidarr or the songs come from MusicBrainz / Cover Art Archive",
         "off": "Off — covers only from the album folder, Lidarr and the songs themselves",
         "help": "For the artists and albums on the Music tab. Only the artist and album names are sent, and each "
                 "cover is looked up once and kept."},
        # Lidarr has its own card on Settings → Integrations ("card"/"page": drawn apart from the encoding choices)
        {"key": "lidarr_url", "label": "Lidarr address", "type": "url", "placeholder": "http://localhost:8686",
         "card": "Lidarr", "page": "integrations", "help": "Optional. The address of Lidarr on your network."},
        {"key": "api_key", "label": "Lidarr API key", "type": "secret", "card": "Lidarr", "page": "integrations",
         "help": "Optional. Lidarr → Settings → General → API Key. Used read-only: the page only asks Lidarr what it sees."},
    ],
    settings_page="encoding",
    validate=validate,
    get={"/api/music": api_music, "/api/music/library": api_library, "/api/music/art": api_art},
    post={"/api/music/scan": api_music_scan, "/api/music/test": test_lidarr},
    tab={"label": "Music", "after": "tv"},          # right after TV Shows (1.46.1: "tabTv" matched nothing, so it went last)
    jobs=[{"name": "scan", "every": 600, "run": every_ten_minutes}],
    toggle=toggle,
)
