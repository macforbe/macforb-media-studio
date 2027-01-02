#!/usr/bin/env python3
"""macenc core: settings file, queue database, folder scans and Plex refresh.

Used by encode.sh (picking the next file), mediaenc (scan / queue) and the web
dashboard. Standard library only.

Files
  config.json      all settings (edit here or on the website's Settings page)
  macenc.db        SQLite: the queue, and what each library file looked like at the last scan
  queue/           inbox: Radarr/Sonarr hook, `mediaenc add` and retries drop text files
                   here (one path per line); they're moved into macenc.db on the next pick
  candidates.tsv   the backlog (res, hdr, kbps, path); done.tsv / skipped.tsv: results

Command line (used by the scripts)
  macenc_core.py pick WORKER [LIST] [audio]  print the next file: "QUEUE<TAB>path" or "BACKLOG<TAB>res<TAB>hdr<TAB>kbps<TAB>path"
                                     (with "audio": also "AUDIO<TAB>path", an audio-only shrink; see audio_shrink.py)
  macenc_core.py add SOURCE PATH...  queue paths (SOURCE: you, retry, download, scan, changed)
  macenc_core.py queue               list the queue
  macenc_core.py queue-count
  macenc_core.py scan                quick scan: queue files changed since the last scan
  macenc_core.py rescan              full rescan of the watch folders
  macenc_core.py plex-refresh PATH   ask Plex to rescan the folder holding PATH
  macenc_core.py folders             print the watch folders, one per line
  macenc_core.py quality RES HDR [WORKER [FILE]]  print "CQ MAXRATE MIN_SAVING CODEC [STYLE]" for encode.sh (Settings →
                                     Encoding); with FILE, STYLE is "animation", "normal", or title-best / title-smaller (a quality chosen on the title's details page)
  macenc_core.py video-length FILE   length of the main video track in seconds (encode.sh's check)
  macenc_core.py checked-small FILE  remember that FILE was checked and isn't worth encoding (encode.sh)
  macenc_core.py worker-env WORKER   shell variables for one GPU worker (used by encode.sh)
  macenc_core.py setting SECTION.NAME [FILE]  print one setting, e.g. encode.audio_only_min_saving
                                     (with FILE: the setting that applies to that file, e.g. TV's own)
  macenc_core.py music-args          the ffmpeg audio options for a music encode, one per line (encode.sh)

Names you'll see in every file
  cfg        the settings: config.json merged over DEFAULTS (load_config())
  con        an open connection to macenc.db; `with db() as con:` saves and closes it afterwards
  worker     one GPU doing encodes ("local" = this PC's RTX 2080 Ti, "ccs" = the RTX 3090 Ti machine)
  backlog    big files found by a full rescan (candidates.tsv); the queue (in macenc.db) goes first
  res / hdr  resolution label (4K, 1080p, 720p, SD) and whether the video is HDR
  CQ         NVENC quality level: lower = better quality and bigger files
"""
import copy, json, os, re, shlex, sqlite3, subprocess, sys, time, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

APP = Path(__file__).resolve().parent
# The scripts run Python with -I, which leaves this folder off the import path; add it so
# helpers like arr_notify and arr_upgrades can be imported from here
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))
VERSION = "1.70.1"   # raise with every change; history in CHANGELOG.md


def find_data_folder():
    """Where the settings and data live (1.26.0): config.json, macenc.db, the .tsv lists, encode.log, logs/,
    cache/, state/, queue/, tmp/, keys/, web/auth.json, backups/. The program folder (APP) only holds code.
      1. MACENC_DATA, if set (tests, Docker)
      2. the folder named in <program folder>/data-folder (written by install.sh and `mediaenc move-data`)
      3. the program folder itself, if it already holds config.json or macenc.db (installs before 1.26.0)
      4. ~/.local/share/macenc (new installs)
    Shell scripts ask `macenc_core.py data-dir`, so every part uses this one answer."""
    if os.environ.get("MACENC_DATA"):
        return Path(os.environ["MACENC_DATA"]).expanduser().resolve()
    pointer = APP / "data-folder"
    try:
        named = pointer.read_text().strip()
        if named:
            return Path(named).expanduser()
    except OSError:
        pass
    if (APP / "config.json").exists() or (APP / "macenc.db").exists():
        return APP
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "macenc"


DATA = find_data_folder()
CONFIG_FILE = DATA / "config.json"
DB_FILE = DATA / "macenc.db"
INBOX = DATA / "queue"
STATE = DATA / "state"
CANDIDATES = DATA / "candidates.tsv"
DONE = DATA / "done.tsv"
SKIPPED = DATA / "skipped.tsv"
LOG = DATA / "encode.log"
AUTH_FILE = DATA / "web" / "auth.json"
CACHE = DATA / "cache"
# What `mediaenc move-data` copies (files and folders inside DATA)
DATA_ITEMS = ["config.json", "macenc.db", "candidates.tsv", "done.tsv", "skipped.tsv", "originals.tsv", "encoded-details.tsv",
              "library-encodings.tsv", "audio.csv", "report.txt", "encode.log", "pathmap.conf", "workers.conf",
              "title-quality.json", "kept-originals.json", "restored-originals.json",
              "events.jsonl", "frames", "thumbnails", "logs", "cache", "state", "queue", "keys", "web/auth.json", "backups", "themes", "cloud-backup"]
VIDEO_EXT = re.compile(r"\.(mkv|mp4|m4v|avi|ts|m2ts|mov|wmv)$", re.I)
# Music files (features/music.py, since 1.43.0): re-encoded to the chosen music format instead of a video re-encode
MUSIC_EXT = re.compile(r"\.(flac|wav|aiff?|alac|m4a|mp3|opus|ogg|mka)$", re.I)
# The music formats you can pick on Settings → Encoding → Music (1.44.0; on Integrations before 1.45.0):
#   format -> (ffmpeg audio encoder, file extension, lossless?)
# Opus is the default: the best sound for the size. AAC and MP3 play on more devices; FLAC is lossless,
# so it ignores the bitrate and only makes sense for uncompressed originals (WAV/AIFF).
MUSIC_FORMATS = {"opus": ("libopus", "opus", False), "aac": ("aac", "m4a", False),
                 "mp3": ("libmp3lame", "mp3", False), "flac": ("flac", "flac", True)}
MUSIC_BITRATES = ("64k", "96k", "128k", "160k", "192k", "224k", "256k", "320k")
# More music choices (1.45.0), all from menus: sample rate, channels, FLAC compression level.
MUSIC_SAMPLE_RATES = ("keep", "44100", "48000")      # Opus always plays at 48 kHz, so it ignores 44100
MUSIC_CHANNELS = ("keep", "stereo", "mono")
MUSIC_FLAC_LEVELS = tuple(str(level) for level in range(13))   # 0 fastest/biggest … 12 slowest/smallest; 8 is FLAC's own "best"
# Before 1.44.0 the bitrate came from a preset; an old config.json keeps its choice through this.
OLD_MUSIC_PRESETS = {"small": "128k", "balanced": "192k", "high": "256k"}
# A file has to be at least this big for a music encode to be worth the CPU time. Smaller than this
# and the result is nearly the same size as the original.
MUSIC_MIN_ENCODE_BYTES = 24_000_000
SETTLE_SECONDS = 120          # a file must be unchanged this long before it's picked (still importing)

DEFAULTS = {
    "watch_folders": {"movies": [], "tv": [], "music": []},   # "music" came with the Music feature (1.43.0)
    "queue": {
        # order the backlog is worked through:
        # list (as found), largest, smallest, 4k_first, 1080p_first,
        # fullest_drive (the drive with the least free space first, its biggest files first)
        "backlog_order": "list",
    },
    "scan": {"hourly": True,
             "daily_rescan": True,    # the hourly scan also runs a full rescan once a day (takes seconds)
             "cleanup": True,         # full rescan tidies up files deleted outside macenc
             "cleanup_limit": 20},    # ...but if more than this vanish at once, only warn (unmounted drive?)
    "plex": {"enabled": False, "url": "http://127.0.0.1:32400", "token": "", "client_id": "",
             "markers": True,      # after an encode, ask Plex to analyse the new file (intro/credit markers)
             "give_way": True},    # pause a GPU's encode while Plex is transcoding on that same GPU
    "mail": {
        "enabled": False, "host": "", "port": 587, "security": "starttls",  # starttls, ssl, none
        "username": "", "password": "", "from": "", "to": "", "time": "08:00",
    },
    "web": {"port": 8095},
    "security": {
        # proxies whose Cf-Connecting-Ip / X-Forwarded-For headers are believed (Cloudflare tunnel, nginx...)
        "trusted_proxies": ["127.0.0.1/32", "::1/128", "172.16.0.0/12"],
        "captcha_after": 2,           # failed logins (per address, 15 min) before a captcha is asked
        "access_log": True,           # logs/access.log (nginx format) + logs/auth.log, for CrowdSec / fail2ban
        "crowdsec": {"enabled": False, "url": "http://127.0.0.1:8080", "api_key": ""},
    },
    # where this PC writes encodes before they replace the original (each worker uses a subfolder)
    "paths": {"temp": str(DATA / "tmp")},
    "about": {"owner": ""},              # name shown on the About page
    "setup": {"wizard_done": False},     # the Setup wizard opens by itself after the first login until it's finished
    # video quality: a preset from ENCODE_PRESETS, or "custom" (values below)
    "encode": {
        "preset": "balanced",
        "custom": {"cq_4k": 27, "cq_1080p": 28, "cq_720p": 28,
                   "max_4k_sdr": 12, "max_4k_hdr": 16, "max_1080p": 6, "max_720p": 3.5},   # Mb/s caps
        "skip_ratio": 1.4,        # only encode files over this x the target bitrate
        "min_saving": 15,         # keep a result only if it is at least this % smaller
        "av1": True,              # use AV1 on GPUs that can encode it (RTX 40-series and newer); off = always HEVC
        "animation": True,        # animated films/shows get stronger compression (ANIMATION_STEP below)
        "audio_only": True,       # HEVC files already small enough: only shrink lossless audio (audio_shrink.py)
        "audio_only_min_saving": 5,   # ...if that saves at least this % of the file
    },
    # pause a GPU's encode when it gets too hot, continue once it has cooled down (macenc_guard.py)
    "heat": {"enabled": True, "pause_at": 85, "resume_at": 75},
    # after each encode, compare a sample of the new file with the original (quality_check.py)
    "quality_check": {"enabled": True, "seconds": 30,
                      "min_ssim": 0.96, "min_vmaf": 90,     # below this the encode is flagged
                      "on_low": "flag"},                    # flag (keep the encode, list it) or keep_original
    # copy the settings and database to another drive every night (macenc_backup.py)
    # (default: a "backups" folder inside the install; better on another drive, Settings → General → Backup)
    "backup": {"enabled": True, "folder": str(DATA / "backups"), "keep": 14, "time": "03:30"},
    # Bazarr (subtitles): asked to re-check a file's subtitles after it is replaced (arr_extras.py)
    "library": {                  # Movies page
        "thumbnails": True,
        "thumb_size": "medium",   # small, medium, large
        "per_page": 50,           # 25, 50, 100
    },
    "audio": {
        "languages": ["eng"],     # always kept (plus tracks with no language tag)
        "original": "asian",      # keep the film's original-language track: asian (anime etc.), always, never
        "lossless": "convert",    # convert (EAC3 5.1 640k / AAC 7.1 768k), small (EAC3 5.1 448k, 7.1 -> 5.1), keep
        "commentary": False,      # keep commentary tracks
        "add_stereo": False,      # add a stereo AAC track when a file has only surround audio
        "extra_stereo": {"codec": "aac", "bitrate": "192k"},   # ...in this format (1.45.0)
        # lossless = "custom" (1.45.0): your own format and bitrate per channel layout. These start as
        # what "convert" does, so picking Custom changes nothing until you change a menu.
        "custom": {"stereo": {"codec": "aac", "bitrate": "256k"},
                   "surround51": {"codec": "eac3", "bitrate": "640k"},
                   "surround71": {"codec": "aac", "bitrate": "768k"}},
    },
    "subtitles": {
        "languages": ["eng"],
        "unknown": True,          # keep subtitles with no language tag
        "forced_only": False,     # keep only "forced" subtitles (signs, foreign dialogue)
        "sdh": True,              # keep SDH / hearing-impaired subtitles
        "image": True,            # keep picture-based subtitles (Blu-ray PGS, DVD VobSub)
    },
    "power": {
        "location": {"country": "", "state": "", "county": "", "city": "", "utility": "", "plan": ""},
        "currency": "$",
        # price per kWh by time of day; periods may wrap midnight; days: all, weekdays, weekends
        "rates": [{"name": "Flat rate", "price": 0.30, "start": "00:00", "end": "00:00", "days": "all"}],
        # extra watts the rest of a machine uses while it encodes (CPU, disks), on top of the GPU reading
        "extra_watts": {},
    },
    # any OpenAI-compatible server (llama.cpp, Ollama, LM Studio...); SearXNG is optional (web search)
    "ai": {"enabled": False, "url": "http://127.0.0.1:8080", "model": "", "key_file": "", "api_key": "",
           "searxng": "", "no_thinking": True},
    "arr": {"radarr": {"url": "http://127.0.0.1:7878", "api_key": ""},
            "sonarr": {"url": "http://127.0.0.1:8989", "api_key": ""},
            "config_dir": "",
            # unmonitor a movie in Radarr once macenc has a good-enough copy (see arr_upgrades.py)
            "stop_upgrades": False, "give_up_days": 90,
            # after an encode, tag the movie/show in Radarr/Sonarr (arr_extras.py)
            "tag_encoded": True, "tag": "macenc-encoded",
            # hold a TV episode while Sonarr is still bringing in more of its season, at most this long
            "wait_for_season": True, "season_wait_hours": 24},
    # pick 4K or 1080p for new movies/shows by popularity (see arr_popularity.py)
    "popularity": {"enabled": False, "min_votes": 250000, "new_days": 365, "new_min_popularity": 60,
                   "min_rating": 6.0, "min_rotten_tomatoes": 0,
                   "radarr_4k_profile": "", "radarr_1080p_profile": "",
                   "sonarr": False, "sonarr_min_votes": 150000, "sonarr_4k_profile": "", "sonarr_1080p_profile": ""},
}
# TV shows can have their own video, audio and subtitle settings (Settings → Encoding → TV, 1.45.0).
# "same_as_movies" on (the default) means TV simply uses the Movies settings above.
DEFAULTS["tv"] = {"same_as_movies": True, "encode": copy.deepcopy(DEFAULTS["encode"]),
                  "audio": copy.deepcopy(DEFAULTS["audio"]), "subtitles": copy.deepcopy(DEFAULTS["subtitles"])}
PER_KIND_SECTIONS = ("encode", "audio", "subtitles")
BACKLOG_ORDERS = ("list", "largest", "smallest", "4k_first", "1080p_first", "fullest_drive")

# Audio formats for lossless movie/TV tracks with Settings → Audio → Custom, and for the extra stereo
# track (1.45.0): name -> label, ffmpeg encoder, most channels it can hold, bitrates offered.
# EAC3 and AC3 hold at most 5.1, so a 7.1 track becomes 5.1 in them. FLAC is lossless (no bitrate),
# "copy" keeps the track exactly as it is.
AUDIO_CODECS = {
    "eac3": {"label": "EAC3 (Dolby Digital Plus)", "encoder": "eac3", "max_channels": 6,
             "bitrates": ["192k", "256k", "384k", "448k", "640k", "768k", "1024k"]},
    "ac3":  {"label": "AC3 (Dolby Digital)", "encoder": "ac3", "max_channels": 6,
             "bitrates": ["192k", "256k", "384k", "448k", "640k"]},
    "aac":  {"label": "AAC", "encoder": "aac", "max_channels": 8,
             "bitrates": ["128k", "160k", "192k", "256k", "320k", "384k", "512k", "640k", "768k", "1024k"]},
    "opus": {"label": "Opus", "encoder": "libopus", "max_channels": 8,
             "bitrates": ["96k", "128k", "160k", "192k", "256k", "320k", "384k", "448k", "512k", "640k", "768k"]},
    "flac": {"label": "FLAC (lossless)", "encoder": "flac", "max_channels": 8, "bitrates": []},
    "copy": {"label": "Keep as it is (lossless, biggest)", "encoder": None, "max_channels": 8, "bitrates": []},
}
EXTRA_STEREO_CODECS = ("aac", "ac3", "eac3", "opus")   # the extra stereo track is always lossy


def lossless_conversion(channels, audio_settings):
    """What a lossless audio track with this many channels becomes, by Settings → Audio:
    (ffmpeg encoder, bitrate or None, output channels or None, title like "EAC3 5.1"), or None to copy it.
    Shared by streams.py (the encode) and audio_shrink.py (its estimate), so the two always agree."""
    mode = audio_settings.get("lossless", "convert")
    if mode == "keep":
        return None
    if mode == "small":
        choice = ("eac3", "448k", "6") if channels >= 3 else ("aac", "192k", None)
    elif mode == "custom":
        layout = "surround71" if channels >= 7 else "surround51" if channels >= 3 else "stereo"
        picked = (audio_settings.get("custom") or {}).get(layout) or DEFAULTS["audio"]["custom"][layout]
        codec = picked.get("codec") if picked.get("codec") in AUDIO_CODECS else DEFAULTS["audio"]["custom"][layout]["codec"]
        info = AUDIO_CODECS[codec]
        if info["encoder"] is None:
            return None
        bitrate = picked.get("bitrate") if picked.get("bitrate") in info["bitrates"] else None
        if info["bitrates"] and not bitrate:
            bitrate = DEFAULTS["audio"]["custom"][layout]["bitrate"] if DEFAULTS["audio"]["custom"][layout]["bitrate"] in info["bitrates"] else info["bitrates"][-1]
        out_channels = None
        if channels >= 7:
            # EAC3/AC3 can't hold 7.1: it becomes 5.1. 6.1 becomes 7.1 in the others (no proper 6.1 layout).
            out_channels = "6" if info["max_channels"] < 7 else ("8" if codec != "flac" else None)
        elif channels >= 3:
            out_channels = "6" if codec != "flac" else None
        choice = (info["encoder"], bitrate, out_channels)
    else:
        # convert: 6.1 is remixed to 7.1 (ffmpeg's AAC has no proper 6.1 layout)
        choice = ("aac", "768k", "8") if channels >= 7 else ("eac3", "640k", "6") if channels >= 3 else ("aac", "256k", None)
    encoder, bitrate, out_channels = choice
    layout = {"8": "7.1", "6": "5.1"}.get(out_channels or "", "7.1" if channels >= 7 else "5.1" if channels >= 3 else "Stereo")
    name = {"libopus": "Opus", "eac3": "EAC3", "ac3": "AC3", "aac": "AAC", "flac": "FLAC"}.get(encoder, encoder.upper())
    return encoder, bitrate, out_channels, f"{name} {layout}"


def extra_stereo_track(audio_settings):
    """(ffmpeg encoder, bitrate, title) for the optional extra stereo track (Settings → Audio)."""
    picked = audio_settings.get("extra_stereo") or {}
    codec = picked.get("codec") if picked.get("codec") in EXTRA_STEREO_CODECS else "aac"
    bitrate = picked.get("bitrate") if picked.get("bitrate") in AUDIO_CODECS[codec]["bitrates"] else "192k"
    if bitrate not in AUDIO_CODECS[codec]["bitrates"]:
        bitrate = AUDIO_CODECS[codec]["bitrates"][0]
    return AUDIO_CODECS[codec]["encoder"], bitrate, f"{AUDIO_CODECS[codec]['label'].split(' (')[0]} Stereo"


def kind_of(path, cfg=None):
    """"movies", "tv" or "music": which watch folders this file is in (None if it's in none of them)."""
    cfg = cfg or load_config()
    for kind in ("tv", "movies", "music"):
        if any(path.startswith(folder.rstrip("/") + "/") for folder in (cfg["watch_folders"].get(kind) or [])):
            return kind
    return None


def config_for(path, cfg=None):
    """The settings that apply to this file. A TV episode uses the TV settings (Settings → Encoding → TV)
    once "Use the Movies settings for TV" is off; everything else uses the settings as they are."""
    cfg = cfg or load_config()
    tv = cfg.get("tv") or {}
    if path and not tv.get("same_as_movies", True) and kind_of(path, cfg) == "tv":
        return dict(cfg, **{section: tv.get(section) or cfg[section] for section in PER_KIND_SECTIONS})
    return cfg


def any_kind(cfg, section, key, default=True):
    """True if this setting is on for movies, or for TV when TV has its own settings
    (for jobs that run over the whole library, like the audio-only search)."""
    if cfg[section].get(key, default):
        return True
    tv = cfg.get("tv") or {}
    return not tv.get("same_as_movies", True) and bool((tv.get(section) or {}).get(key, default))
APP_KEY = DATA / "keys" / "id_ed25519"      # SSH key macenc uses for machines added on the website

# CQ (lower = better quality, bigger) and bitrate caps (Mb/s) per resolution.
ENCODE_PRESETS = {
    "smaller":  {"label": "Smaller files", "cq_4k": 29, "cq_1080p": 30, "cq_720p": 30,
                 "max_4k_sdr": 10, "max_4k_hdr": 13, "max_1080p": 5, "max_720p": 3,
                 "about": "About 15–20% smaller than Balanced. A slight softening you may notice up close on grainy films."},
    "balanced": {"label": "Balanced (recommended)", "cq_4k": 27, "cq_1080p": 28, "cq_720p": 28,
                 "max_4k_sdr": 12, "max_4k_hdr": 16, "max_1080p": 6, "max_720p": 3.5,
                 "about": "Looks like the original on a TV, typically 50–70% smaller. The best size for the quality."},
    "quality":  {"label": "Best quality", "cq_4k": 24, "cq_1080p": 25, "cq_720p": 25,
                 "max_4k_sdr": 18, "max_4k_hdr": 22, "max_1080p": 9, "max_720p": 5,
                 "about": "For big screens and projectors. About 30–40% bigger than Balanced, still far smaller than the original."},
}

# 2-letter and alternative codes -> the 3-letter codes video files use
LANG_ALIASES = {"en": "eng", "es": "spa", "fr": "fre", "fra": "fre", "de": "ger", "deu": "ger", "it": "ita",
                "pt": "por", "ja": "jpn", "ko": "kor", "zh": "chi", "zho": "chi", "cmn": "chi", "ru": "rus",
                "nl": "dut", "nld": "dut", "sv": "swe", "no": "nor", "nb": "nor", "da": "dan", "fi": "fin",
                "pl": "pol", "hi": "hin", "ar": "ara", "tr": "tur", "he": "heb", "el": "gre", "ell": "gre",
                "cs": "cze", "ces": "cze", "hu": "hun", "th": "tha", "vi": "vie", "id": "ind", "uk": "ukr"}
ASIAN = {"jpn", "kor", "chi", "yue"}


def lang_code(code):
    cleaned = (code or "").strip().lower()
    return LANG_ALIASES.get(cleaned, cleaned)


# Animated films and shows (flat colours, clean lines) look the same with much less data, so they get
# a higher CQ and a lower bitrate cap than live action (Settings → Encoding → Animation).
ANIMATION_STEP = {"cq": 2, "cap": 0.8}


def quality(res, hdr, cfg=None, animated=False):
    """(cq, maxrate) for a resolution, from the chosen preset (stronger for animation)."""
    cfg = cfg or load_config()
    cq, max_rate = _preset_quality(res, hdr, cfg)
    if animated and cfg["encode"].get("animation", True):
        return cq + ANIMATION_STEP["cq"], round(max_rate * ANIMATION_STEP["cap"], 2)
    return cq, max_rate


def title_choice(path, cfg):
    """A quality preset chosen for this file's movie/show on its details page ('quality' or 'smaller'), or None.
    Comes from features (features/title_quality.py, hook "encode_quality")."""
    import macenc_features
    for _, level in macenc_features.run_hook("encode_quality", path, cfg):
        if level in ENCODE_PRESETS:
            return level
    return None


def excluded(path, cfg):
    """Why this file must never be encoded (a feature's "exclude" hook, e.g. Never encode on its details page), or None."""
    import macenc_features
    for name, reason in macenc_features.run_hook("exclude", path, cfg):
        if reason and isinstance(reason, str) and not reason.startswith(f"{name}: "):   # "<name>: Error…" = the hook failed
            return reason
    return None


def _preset_quality(res, hdr, cfg):
    encode_settings = cfg["encode"]
    levels = encode_settings["custom"] if encode_settings["preset"] == "custom" else ENCODE_PRESETS.get(encode_settings["preset"], ENCODE_PRESETS["balanced"])
    if res == "4K":
        return levels["cq_4k"], levels["max_4k_hdr" if hdr else "max_4k_sdr"]
    if res == "1080p":
        return levels["cq_1080p"], levels["max_1080p"]
    return levels["cq_720p"], levels["max_720p"]

def worker_can_av1(worker):
    """True if this worker's GPU passed the AV1 test encode.sh runs when the worker starts
    (the result is kept in state/<worker>/av1: "1" yes, "0" no, missing = not tested yet)."""
    try:
        return (STATE / worker / "av1").read_text().strip() == "1"
    except OSError:
        return False


def codec_for(worker, cfg=None):
    """"av1" when AV1 is switched on (Settings → Encoding) and this worker's GPU can encode it, else "hevc"."""
    cfg = cfg or load_config()
    return "av1" if cfg["encode"].get("av1", True) and worker_can_av1(worker) else "hevc"   # (CPU worker: tested 0)


def av1_quality(cq, max_rate_mbps):
    """The same picture quality on the AV1 scale. AV1's quality number runs 0-63 where HEVC's runs
    0-51, so the number is scaled to match (HEVC 28 -> AV1 35). AV1 needs about a quarter less
    bitrate for the same picture, so the bitrate cap is 25% lower."""
    return round(cq * 63 / 51), max_rate_mbps * 0.75


# A new install knows only this PC; GPUs are ticked on the Settings page.
LEGACY = {"machines": {"this-pc": {"name": "This PC", "type": "local"}}, "workers": {}}


# ------------------------------------------------------------- settings ---
def _merge(base, extra):
    merged = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        merged[k] = _merge(merged[k], v) if isinstance(merged.get(k), dict) and isinstance(v, dict) else v
    return merged


def load_config():
    try:
        user = json.loads(CONFIG_FILE.read_text())
    except FileNotFoundError:
        user = {}
    music = user.get("music")
    if isinstance(music, dict) and "bitrate" not in music and music.get("preset") in OLD_MUSIC_PRESETS:
        # a config.json from 1.43 chose a preset, not a bitrate: keep what it chose (1.44.0)
        music["bitrate"] = OLD_MUSIC_PRESETS[music["preset"]]
    return _merge(all_defaults(), user)


_all_defaults = []


def all_defaults():
    """DEFAULTS plus the default settings of every feature in features/ (macenc_features.py), read once."""
    if not _all_defaults:
        try:
            import macenc_features
            feature_defaults = macenc_features.defaults()
        except Exception:            # a broken feature file must never stop the encoders
            feature_defaults = {}
        _all_defaults.append({**feature_defaults, **DEFAULTS})
    return _all_defaults[0]


def machines(cfg=None):
    return (cfg or load_config()).get("machines") or LEGACY["machines"]


CPU_WORKER_ID = "this-pc-cpu"     # the CPU-only music worker (Settings → GPUs & machines, 1.46.0)


def workers(cfg=None):
    """Worker id -> {machine, gpu_uuid, gpu_name, unit} (a CPU-only music worker has "cpu": True, no GPU)."""
    result = {}
    for worker_id, settings in ((cfg or load_config()).get("workers") or LEGACY["workers"]).items():
        result[worker_id] = dict(settings, unit=settings.get("unit") or f"media-encode@{worker_id}.service")
    return result


def worker_label(wid, cfg=None):
    cfg = cfg or load_config()
    worker = workers(cfg)[wid]
    return f'{worker.get("gpu_name") or "GPU"} ({machines(cfg).get(worker["machine"], {}).get("name", worker["machine"])})'


def ssh_cmd(m, extra=()):
    """ssh command line for a machine from the machine list."""
    return ["ssh", "-i", m["key"], "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
            "-o", "StrictHostKeyChecking=accept-new", "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=4",
            *extra, "-p", str(m.get("port") or 22), f'{m["user"]}@{m["host"]}']


def worker_is_cpu(worker_id, cfg=None):
    """True for the CPU-only music worker: it has no graphics card and only encodes music."""
    return bool(workers(cfg or load_config()).get(worker_id, {}).get("cpu"))


def has_cpu_worker(cfg=None):
    """True when a CPU-only music worker is set up: then music is left to it and the GPUs keep to video."""
    return any(worker.get("cpu") for worker in workers(cfg or load_config()).values())


def worker_is_remote(worker_id, cfg=None):
    """True when this worker's GPU is in another machine (reached over SSH), so files are copied there."""
    cfg = cfg or load_config()
    try:
        worker = workers(cfg)[worker_id]
        return machines(cfg)[worker["machine"]]["type"] == "ssh"
    except (KeyError, TypeError):
        return False                       # unknown worker: treat it like this PC's (the old behaviour)


def worker_env(wid):
    """Shell variables encode.sh needs for one worker (eval'd by encode.sh and mediaenc)."""
    cfg = load_config()
    all_workers = workers(cfg)
    if wid not in all_workers:
        raise SystemExit(f"unknown worker {wid}")
    worker = all_workers[wid]
    machine = machines(cfg)[worker["machine"]]
    quote = shlex.quote
    lines = [f"KIND={'remote' if machine['type'] == 'ssh' else 'local'}", f"GPU_UUID={quote(worker.get('gpu_uuid') or '')}",
             f"CPU_ONLY={1 if worker.get('cpu') else 0}",
             f"GPU_LABEL={quote(worker_label(wid, cfg))}", f"MACHINE={quote(machine['name'])}", f"UNIT={quote(worker['unit'])}",
             f"TMP_ROOT={quote(cfg['paths']['temp'].rstrip('/') or str(DATA / 'tmp'))}"]
    if machine["type"] == "ssh":
        ssh_command = ssh_cmd(machine, ["-c", "aes128-gcm@openssh.com"])
        lines += [f"RMT_TMP={quote(machine['tmp'].rstrip('/') + '/' + wid)}",
                  "RMT_SSH=(" + " ".join(quote(part) for part in ssh_command) + ")",
                  'rmt_ssh() { "${RMT_SSH[@]}" "$@"; }']
    return "\n".join(lines)


def shell_workers():
    """WORKERS array plus UNIT_OF / GPU_OF maps, for mediaenc."""
    cfg = load_config()
    all_workers = workers(cfg)
    quote = shlex.quote
    return "\n".join(["WORKERS=(" + " ".join(quote(worker_id) for worker_id in all_workers) + ")",
                      "declare -A UNIT_OF=(" + " ".join(f"[{quote(k)}]={quote(v['unit'])}" for k, v in all_workers.items()) + ")",
                      "declare -A GPU_OF=(" + " ".join(f"[{quote(k)}]={quote(worker_label(k, cfg))}" for k in all_workers) + ")"])


GPU_QUERY = "--query-gpu=index,uuid,name,memory.total,temperature.gpu,utilization.gpu"


def parse_gpu_list(text):
    gpus = []
    for line in text.strip().splitlines():
        fields = [x.strip() for x in line.split(",")]
        if len(fields) >= 4 and fields[1].startswith("GPU-"):
            gpus.append({"index": fields[0], "uuid": fields[1], "name": fields[2].replace("NVIDIA GeForce ", "").replace("NVIDIA ", ""),
                         "memory_mib": fields[3]})
    return gpus


def run_on(m, command, timeout=20):
    """Run a shell command on a machine (here, or over SSH). Returns (rc, stdout, stderr)."""
    if m["type"] == "ssh":
        argv = ssh_cmd(m) + [command]
    else:
        argv = ["bash", "-c", command]
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        return result.returncode, result.stdout, result.stderr
    except subprocess.TimeoutExpired:
        return 124, "", "timed out"


def detect_gpus(machine_id, cfg=None):
    cfg = cfg or load_config()
    machine = machines(cfg)[machine_id]
    exit_code, output, errors = run_on(machine, f"nvidia-smi {GPU_QUERY} --format=csv,noheader,nounits")
    if exit_code != 0:
        raise ValueError(f"Couldn't list GPUs on {machine['name']}: {(errors or output).strip()[:200] or 'rc ' + str(exit_code)}")
    used = {worker["gpu_uuid"]: worker_id for worker_id, worker in workers(cfg).items() if worker["machine"] == machine_id and worker.get("gpu_uuid")}
    gpus = parse_gpu_list(output)
    for gpu in gpus:
        gpu["worker"] = used.get(gpu["uuid"])
    return gpus


def test_machine(m):
    """Check a machine can be used: SSH, NVIDIA driver, ffmpeg with NVENC, scratch folder."""
    checks = []
    exit_code, output, errors = run_on(m, "echo ok")
    checks.append(("SSH login", exit_code == 0, "ok" if exit_code == 0 else (errors.strip()[:200] or f"rc {exit_code}")))
    if exit_code != 0:
        return checks
    exit_code, output, errors = run_on(m, f"nvidia-smi {GPU_QUERY} --format=csv,noheader,nounits")
    gpus = parse_gpu_list(output) if exit_code == 0 else []
    checks.append(("NVIDIA GPUs", bool(gpus), ", ".join(gpu["name"] for gpu in gpus) or (errors.strip()[:200] or "nvidia-smi not found")))
    exit_code, output, errors = run_on(m, "ffmpeg -hide_banner -encoders 2>/dev/null | grep -c hevc_nvenc")
    checks.append(("ffmpeg with hevc_nvenc", exit_code == 0 and output.strip() not in ("", "0"),
                   "found" if exit_code == 0 and output.strip() not in ("", "0") else "install ffmpeg built with NVENC (e.g. apt install ffmpeg)"))
    if m["type"] == "ssh":
        scratch = shlex.quote(m["tmp"])
        exit_code, output, errors = run_on(m, f"mkdir -p {scratch} && touch {scratch}/.w && rm {scratch}/.w && df -BG --output=avail {scratch} | tail -1")
        checks.append(("Scratch folder writable", exit_code == 0, f"{output.strip()} free" if exit_code == 0 else (errors.strip()[:200] or "not writable")))
    return checks


def ensure_app_key():
    if not APP_KEY.exists():
        APP_KEY.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "macenc@" + os.uname().nodename,
                        "-f", str(APP_KEY)], check=True, stdin=subprocess.DEVNULL)
    return APP_KEY.with_suffix(".pub").read_text().strip()


def install_key_with_password(host, port, user, password):
    """One-time: copy macenc's public key to a machine using its password. The password is only
    handed to ssh for this one login (through SSH_ASKPASS) and is never written to disk."""
    ensure_app_key()
    helper = DATA / "keys" / "askpass.sh"
    if not helper.exists():
        helper.write_text('#!/bin/sh\nprintf "%s\\n" "$MACENC_SSH_PASSWORD"\n')
        helper.chmod(0o700)
    env = dict(os.environ, SSH_ASKPASS=str(helper), SSH_ASKPASS_REQUIRE="force", DISPLAY=":0",
               MACENC_SSH_PASSWORD=password)
    result = subprocess.run(["ssh-copy-id", "-i", str(APP_KEY.with_suffix(".pub")), "-o", "StrictHostKeyChecking=accept-new",
                        "-o", "PreferredAuthentications=password,keyboard-interactive", "-o", "PubkeyAuthentication=no",
                        "-o", "ConnectTimeout=10", "-p", str(port), f"{user}@{host}"],
                       capture_output=True, text=True, timeout=60, env=env, stdin=subprocess.DEVNULL)
    if result.returncode != 0:
        raise ValueError("Couldn't install the key: " + (result.stderr.strip().splitlines() or ["wrong password?"])[-1][:200])
    return "Key installed. macenc can now log in without the password (it wasn't saved)."


def save_config(cfg):
    """Write config.json safely: to a private temp file first, then swap it in.
    The file holds passwords and API keys, so it is created readable by you only (600),
    and every save gets its own temp name so two saves at once can't mix."""
    DATA.mkdir(parents=True, exist_ok=True)
    temp_path = CONFIG_FILE.with_name(f".config.{os.getpid()}.{time.monotonic_ns()}.tmp")
    file_handle = os.open(temp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(file_handle, "w") as temp_file:
            temp_file.write(json.dumps(cfg, indent=2) + "\n")
        os.replace(temp_path, CONFIG_FILE)
    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise


def watch_folders(cfg=None, kinds=("movies", "tv")):
    """Folders macenc scans. kinds selects which folders: ("movies", "tv") is the default; the Music
    feature (features/music.py) uses ("music",) for its own folders."""
    cfg = cfg or load_config()
    folders = []
    for kind in kinds:
        folders += (cfg["watch_folders"].get(kind) or [])
    return [f.rstrip("/") for f in folders if f]


def in_watch_folders(path, cfg=None):
    return any(path.startswith(f + "/") for f in watch_folders(cfg, ("movies", "tv", "music")))


# ------------------------------------------------------------- database ---
class Database(sqlite3.Connection):
    """A database connection that, used as `with db() as con:`, saves the changes
    (or undoes them on an error) and then closes itself."""

    def __exit__(self, error_type, error, traceback):
        try:
            return super().__exit__(error_type, error, traceback)
        finally:
            self.close()


def db(busy_timeout=30):
    """A database connection. `with db() as con:` saves and closes it; when a caller returns from
    inside the block it must close the connection itself (pick() does, in a finally).
    busy_timeout: seconds to wait for another process's lock before failing."""
    DATA.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_FILE, timeout=busy_timeout, factory=Database)
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript("""
        CREATE TABLE IF NOT EXISTS queue (
            id INTEGER PRIMARY KEY, path TEXT UNIQUE NOT NULL, source TEXT NOT NULL,
            added REAL NOT NULL, priority INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS files (          -- what each library file looked like when last checked
            path TEXT PRIMARY KEY, size INTEGER, mtime REAL, verdict TEXT, checked REAL);
        CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS audio_checked (  -- audio_shrink.py: saving 0 = not worth an audio-only shrink
            path TEXT PRIMARY KEY, size INTEGER, mtime REAL, saving INTEGER, checked REAL);
        CREATE TABLE IF NOT EXISTS quality_scores ( -- quality_check.py: one row per checked encode
            path TEXT PRIMARY KEY, method TEXT, score REAL, low INTEGER, kept TEXT, checked REAL);
        CREATE TABLE IF NOT EXISTS plex_analyze (   -- files waiting for Plex to finish its rescan before analysing
            path TEXT PRIMARY KEY, due REAL, tries INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS sessions (        -- dashboard logins (1.48.8): only the token's hash, never the token
            token_hash TEXT PRIMARY KEY, expires REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS attempts (        -- encode failures (1.49.0): retry a few times, then quarantine
            path TEXT PRIMARY KEY, reason TEXT, attempts INTEGER DEFAULT 1,
            first_seen REAL, last_seen REAL, size INTEGER, mtime REAL,
            state TEXT DEFAULT 'retrying', arr_action TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS audit (           -- who changed what in the dashboard (1.52.0): names only, never secrets
            id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, event TEXT NOT NULL, detail TEXT DEFAULT '');
    """)
    return con


def audit(event, detail=""):
    """Record a dashboard action (settings, worker control, account, restore, update).
    Names and ids only — never passwords, keys or tokens. Never raises: an audit
    failure must not break the action itself."""
    try:
        with db() as con:
            con.execute("INSERT INTO audit(at, event, detail) VALUES(?, ?, ?)", (time.time(), str(event)[:80], str(detail)[:300]))
    except Exception:
        pass


def audit_list(limit=100):
    """[{at, event, detail}] newest first, for the Audit log tab."""
    with db() as con:
        return [{"at": r[0], "event": r[1], "detail": r[2]}
                for r in con.execute("SELECT at, event, detail FROM audit ORDER BY id DESC LIMIT ?", (int(limit),))]


def meta_get(con, key, default=None):
    row = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def meta_set(con, key, value):
    con.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, str(value)))


def pathmap():
    pairs = []
    try:
        for line in (DATA / "pathmap.conf").read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                container_path, host_path = (x.strip().rstrip("/") for x in line.split("=", 1))
                pairs.append((container_path, host_path))
    except OSError:
        pass
    return pairs


def to_host(path, maps=None):
    for container_path, host_path in maps if maps is not None else pathmap():
        if path.startswith(container_path + "/"):
            return host_path + path[len(container_path):]
    return path


SOURCE_OF_PREFIX = {"arr": "download", "add": "you", "scan": "scan", "retry": "retry", "later": "retry"}


def import_inbox(con):
    """Move paths dropped in queue/ (by the arr hook, mediaenc, retries) into the database."""
    path_map = pathmap()

    def modified_time(inbox_file):
        try:
            return inbox_file.stat().st_mtime
        except FileNotFoundError:      # another process already took it
            return 0

    for inbox_file in sorted(INBOX.glob("*"), key=modified_time):
        # skip hidden files and ".tmp" files: they are still being written
        if inbox_file.name.startswith(".") or inbox_file.name.endswith(".tmp") or inbox_file.is_dir():
            continue
        # Claim the file by renaming it first, so the web page and an encoder that
        # both import at the same moment can't add it twice (or crash on a missing file).
        claimed = inbox_file.with_name(f".importing-{os.getpid()}-{inbox_file.name}")
        try:
            added = inbox_file.stat().st_mtime
            inbox_file.rename(claimed)
        except FileNotFoundError:
            continue
        source = SOURCE_OF_PREFIX.get(inbox_file.name.split("-", 1)[0], "you")
        for line in claimed.read_text(errors="replace").splitlines():
            if line.strip():
                add_to_queue(con, to_host(line.strip(), path_map), source, added)
        claimed.unlink()
    con.commit()


def add_to_queue(con, path, source, added=None):
    """Add a path; returns True if it was new to the queue."""
    cursor = con.execute("INSERT OR IGNORE INTO queue(path, source, added) VALUES(?,?,?)",
                      (path, source, added or time.time()))
    return cursor.rowcount == 1


def queue_items(con=None):
    opened_here = con is None
    con = con or db()
    try:
        import_inbox(con)
        rows = con.execute("SELECT id, path, source, added, priority FROM queue "
                           "ORDER BY priority DESC, added, id").fetchall()
        return [{"id": row[0], "file": row[1], "name": os.path.basename(row[1]), "source": row[2],
                 "added": row[3], "priority": row[4]} for row in rows]
    finally:
        if opened_here:
            con.close()


def queue_remove(item_id):
    with db() as con:
        return con.execute("DELETE FROM queue WHERE id=?", (item_id,)).rowcount


def queue_to_top(item_id):
    with db() as con:
        highest = con.execute("SELECT COALESCE(MAX(priority),0) FROM queue").fetchone()[0]
        return con.execute("UPDATE queue SET priority=? WHERE id=?", (highest + 1, item_id)).rowcount


# ------------------------------------------------------- results files ---
def read_done():
    done = {}
    try:
        for line in DONE.read_text(errors="replace").splitlines():
            fields = line.split("\t")
            if len(fields) >= 3 and fields[1].isdigit() and fields[2].isdigit():
                done[fields[0]] = (int(fields[1]), int(fields[2]))      # last entry wins
    except FileNotFoundError:
        pass
    return done


def read_skipped():
    reasons = {}
    try:
        for line in SKIPPED.read_text(errors="replace").splitlines():
            fields = line.split("\t")
            reasons[fields[0]] = fields[1] if len(fields) > 1 else ""
    except FileNotFoundError:
        pass
    return reasons


def read_candidates(path=CANDIDATES):
    items = []
    try:
        for i, line in enumerate(Path(path).read_text(errors="replace").splitlines()):
            fields = line.split("\t")
            if len(fields) >= 4:
                items.append({"res": fields[0], "hdr": fields[1], "kbps": int(fields[2]) if fields[2].isdigit() else 0,
                              "path": fields[3], "pos": i})
    except FileNotFoundError:
        pass
    return items


def claimed_paths():
    """Files a GPU is working on now: one file per claim in state/claims, holding "worker<TAB>path".
    An EMPTY claim older than 2 minutes is left over from a worker that stopped between creating the file
    and writing into it. It names no file, yet still blocks its file: pick() offered that file, the claim
    failed, and both GPUs sat "Backlog done" for 1.5 hours with 681 files waiting (2026-12-14). Clear those."""
    paths = set()
    for claim_file in (STATE / "claims").glob("*"):
        try:
            text = claim_file.read_text().rstrip("\n")
            if not text and time.time() - claim_file.stat().st_mtime > 120:
                claim_file.unlink()
                log_line(f"Cleared an empty claim left by a stopped worker ({claim_file.name})")
                continue
            paths.add(text.split("\t")[-1])
        except OSError:
            pass
    paths.discard("")
    return paths


def sort_backlog(items, order):
    rank = {"4K": 0, "1080p": 1, "720p": 2}
    if order == "largest":
        return sorted(items, key=lambda c: -c.get("size", 0))
    if order == "smallest":
        return sorted(items, key=lambda c: c.get("size", 0))
    if order == "4k_first":
        return sorted(items, key=lambda c: (rank.get(c["res"], 3), c["pos"]))
    if order == "1080p_first":
        return sorted(items, key=lambda c: ({"1080p": 0, "4K": 1}.get(c["res"], 2), c["pos"]))
    if order == "fullest_drive":
        # Free space on the drive holding each file, as a share of that drive (0.03 = 3% free).
        # Measured on every pick, so when encoding has freed enough space on the fullest drive
        # that another drive is now fuller, the workers move on to that one by themselves.
        free_share_by_drive = {}

        def free_share(item):
            try:
                drive = os.stat(item["path"]).st_dev
                if drive not in free_share_by_drive:
                    disk = os.statvfs(item["path"])
                    free_share_by_drive[drive] = disk.f_bavail / disk.f_blocks if disk.f_blocks else 1.0
                return free_share_by_drive[drive]
            except OSError:
                return 1.0
        return sorted(items, key=lambda c: (round(free_share(c), 3), -c.get("size", 0)))
    return items


def backlog(cfg=None, with_claimed=True):
    """Backlog files still to do, in the order they'll be encoded."""
    cfg = cfg or load_config()
    done, skipped, claimed = read_done(), read_skipped(), claimed_paths()
    folders = watch_folders(cfg, ("movies", "tv", "music"))
    todo = []
    for item in read_candidates():
        path = item["path"]
        if path in done or path in skipped or not any(path.startswith(f + "/") for f in folders):
            continue
        if excluded(path, cfg):                   # "Never encode" on its details page
            continue
        try:
            item["size"] = os.stat(path).st_size
        except OSError:
            continue
        item["claimed"] = path in claimed
        if item["claimed"] and not with_claimed:
            continue
        todo.append(item)
    return sort_backlog(todo, cfg["queue"]["backlog_order"])


# ------------------------------------------------ try it first (1.66.0) ---
# "Try it first" (features/simple.py) encodes a few files and waits for the person's answer before anything
# else is touched. trial.json is there from the start of a trial until "Looks good":
#   {"state": "running", "files": [paths], "started": time}   only these files are encoded
#   {"state": "held", ...}                                    the person undid them: nothing is encoded
TRIAL_FILE = DATA / "trial.json"


def trial():
    """The "Try it first" going on now, or None. A file that can't be read counts as held: better to
    encode nothing than everything."""
    try:
        found = json.loads(TRIAL_FILE.read_text())
        return {"state": "running" if found.get("state") == "running" else "held",
                "files": [str(path) for path in found.get("files") or []], "started": found.get("started") or 0}
    except FileNotFoundError:
        return None
    except (OSError, ValueError, AttributeError):
        return {"state": "held", "files": [], "started": 0}


def trial_files():
    """The files whose originals must be kept: those of the trial going on now."""
    current = trial()
    return set(current["files"]) if current else set()


def _pick_trial(con, current, cfg, cpu_worker):
    """pick() during a trial: only its files, never the queue or the rest of the backlog."""
    if current["state"] != "running" or cpu_worker:
        return ""
    quarantined = {row[0] for row in con.execute("SELECT path FROM attempts WHERE state='quarantined'")}
    for item in backlog(cfg, with_claimed=False):
        if item["path"] in current["files"] and item["path"] not in quarantined:
            con.execute("DELETE FROM queue WHERE path=?", (item["path"],))     # (a retry also queues it)
            return f"BACKLOG\t{item['res']}\t{item['hdr']}\t{item['kbps']}\t{item['path']}"
    return ""


# ---------------------------------------------------------------- pick ---
def pick(worker, list_file=None, audio_ok=False):
    """Next file for a worker. Called by encode.sh while it holds state/pick.lock.
    audio_ok: this encode.sh knows audio-only jobs (1.20.0 and newer) and music files (1.43.0);
    an older one still running isn't offered them."""
    cfg = load_config()
    claimed = claimed_paths()
    # Music is encoded on the CPU of the PC that has the files, so a worker on another machine is never
    # offered it, and a queued music file stays in the queue for a local worker. Before 1.45.1 a remote
    # worker was handed it, turned it down and asked again at once: the queue row was already deleted
    # (the file was lost from the queue until the next scan) and a backlog file came back every time,
    # so the worker spun on pick() for hours and never noticed a stop request.
    # With a CPU-only music worker (1.46.0) music is its job alone: the GPU workers keep to movies and TV,
    # and the CPU worker is offered nothing else (it has no graphics card for video).
    cpu_worker = worker_is_cpu(worker, cfg)
    music_ok = audio_ok and not worker_is_remote(worker, cfg) and (cpu_worker or not has_cpu_worker(cfg))
    # The Music scan writes while it walks the folders, so this read can meet a locked database.
    # Waiting is the whole answer: pick() runs every 30 seconds and the scan finishes, so waiting
    # turns a "database is locked" crash into a pick a moment later. (1.43.1)
    # The connection is closed in a finally, because returning from inside the try used to leave
    # the queue row undeleted and the connection open — an encoded file stayed queued. (1.43.1)
    con = db(busy_timeout=60)
    try:
        import_inbox(con)
        current_trial = trial()
        if current_trial:
            return _pick_trial(con, current_trial, cfg, cpu_worker)
        quarantined = {row[0]: (row[1], row[2]) for row in
                       con.execute("SELECT path, size, mtime FROM attempts WHERE state='quarantined'").fetchall()}
        now = time.time()
        for queue_id, path, added in con.execute("SELECT id, path, added FROM queue ORDER BY priority DESC, added, id").fetchall():
            if path in claimed:
                continue
            if path in quarantined:
                try:
                    if _same_file(path, quarantined[path]):
                        continue                              # still the file that kept failing
                except OSError:
                    pass
                con.execute("DELETE FROM attempts WHERE path=?", (path,))   # changed on disk: judge it afresh
            try:
                if now - os.stat(path).st_mtime < SETTLE_SECONDS:
                    continue                          # still being written/imported: leave it for later
            except FileNotFoundError:
                # The file is gone. An encoded music file is the usual reason: the Opus replace()
                # moved the source aside, so the queue row can never be encoded again. Drop the row
                # here — encode.sh sees an empty pick and stops asking for it. Leaving the row in
                # place meant the queue stayed full of finished files and the encoder idled. (1.43.1)
                con.execute("DELETE FROM queue WHERE id=?", (queue_id,))
                continue
            except OSError:
                continue                              # unreadable: leave it, another pass can try
            if waiting_for_season(path, added, cfg):
                continue                              # more of this season is still arriving: do it all together
            if MUSIC_EXT.search(path) and not music_ok:
                continue                              # music waits in the queue for a worker that can do it
            if cpu_worker and not MUSIC_EXT.search(path):
                continue                              # video stays in the queue for a GPU worker
            con.execute("DELETE FROM queue WHERE id=?", (queue_id,))
            reason = excluded(path, cfg)
            if reason:                                # "Never encode" on its details page: drop it from the queue
                log_line(f"QUEUE skip ({reason}): {path}")
                continue
            if music_ok and MUSIC_EXT.search(path):
                return f"MUSIC\t{path}"               # a music file (features/music.py): encoded on the CPU
            return f"QUEUE\t{path}"
        if list_file and Path(list_file).resolve() != CANDIDATES.resolve():
            items = [item for item in read_candidates(list_file) if item["path"] not in claimed]
        else:
            items = backlog(cfg, with_claimed=False)
        queued = {entry["file"] for entry in queue_items()}
        for item in items:
            if item["path"] in queued or not os.path.isfile(item["path"]):
                continue
            if item["path"] in quarantined:
                if _same_file(item["path"], quarantined[item["path"]]):
                    continue
                con.execute("DELETE FROM attempts WHERE path=?", (item["path"],))   # changed on disk
            if MUSIC_EXT.search(item["path"]) and not music_ok:
                continue                                    # music is for a local worker (see music_ok above)
            if cpu_worker and not MUSIC_EXT.search(item["path"]):
                continue                                    # video is for the GPU workers
            if music_ok and MUSIC_EXT.search(item["path"]):
                return f"MUSIC\t{item['path']}"             # music backlog (features/music.py): Opus on the CPU
            return f"BACKLOG\t{item['res']}\t{item['hdr']}\t{item['kbps']}\t{item['path']}"
        # The video backlog is done: shrink the audio of files whose video is already small
        if audio_ok and not cpu_worker and any_kind(cfg, "encode", "audio_only"):
            import audio_shrink
            for item in audio_shrink.candidates():
                if item["path"] not in claimed and item["path"] not in queued:
                    return f"AUDIO\t{item['path']}"
    finally:
        # Save the queue rows deleted above before closing. Without the commit, closing threw the
        # deletes away: a picked file and a gone (already encoded) music file stayed queued, and every
        # pick read past them again. (1.46.0)
        con.commit()
        con.close()                        # closes on every path, including the returns above
    return ""


# ---------------------------------------------------------- quarantine (1.49.0) ---
# A file that keeps failing ffmpeg is retried a few times, then quarantined: pick()
# leaves it alone until it changes on disk or a person retries it from the
# Quarantine tab. With Settings -> Encoding -> Quarantine -> "delete and ask for a new
# download" on, quarantine-arr also deletes it through Radarr/Sonarr and asks them
# to monitor and search again, so a bad copy can be replaced by a fresh download.
def _same_file(path, fingerprint):
    """True when the file on disk is the one recorded (same size, same mtime)."""
    info = os.stat(path)
    return info.st_size == fingerprint[0] and abs(info.st_mtime - (fingerprint[1] or 0)) <= 1.0


def quarantine_max_attempts(cfg=None):
    try:
        return max(1, min(10, int((cfg or load_config()).get("quarantine", {}).get("max_attempts", 3))))
    except (TypeError, ValueError):
        return 3


def record_failure(path, reason, cfg=None):
    """Record one ffmpeg failure for path; return "retry" or "quarantine"."""
    cfg = cfg or load_config()
    limit = quarantine_max_attempts(cfg)
    try:
        info = os.stat(path)
        size, mtime = info.st_size, info.st_mtime
    except OSError:
        size, mtime = 0, 0
    now = time.time()
    with db() as con:
        row = con.execute("SELECT attempts, first_seen FROM attempts WHERE path=?", (path,)).fetchone()
        count = (row[0] if row else 0) + 1
        first_seen = row[1] if row else now
        state = "quarantined" if count >= limit else "retrying"
        con.execute("""INSERT INTO attempts(path, reason, attempts, first_seen, last_seen, size, mtime, state)
                       VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(path) DO UPDATE SET reason=excluded.reason, attempts=excluded.attempts,
                         last_seen=excluded.last_seen, size=excluded.size, mtime=excluded.mtime, state=excluded.state""",
                    (path, reason, count, first_seen, now, size, mtime, state))
    return state


def quarantined_list():
    """[{path, reason, attempts, first_seen, last_seen, size, mtime, state, arr_action}] newest first."""
    with db() as con:
        rows = con.execute("SELECT path, reason, attempts, first_seen, last_seen, size, mtime, state, arr_action "
                           "FROM attempts ORDER BY last_seen DESC").fetchall()
    return [{"path": r[0], "reason": r[1], "attempts": r[2], "first_seen": r[3], "last_seen": r[4],
             "size": r[5], "mtime": r[6], "state": r[7], "arr_action": r[8] or "",
             "exists": os.path.isfile(r[0])} for r in rows]


def clear_quarantine(path):
    with db() as con:
        con.execute("DELETE FROM attempts WHERE path=?", (path,))


def requeue_quarantined(path):
    """A person asked for a retry: forget the failures and queue the file again."""
    with db() as con:
        con.execute("DELETE FROM attempts WHERE path=?", (path,))
        if not os.path.isfile(path) or not in_watch_folders(path):
            raise ValueError("That file is no longer in a watch folder.")
        add_to_queue(con, path, "quarantine-retry")



def _arr_put(url, key, path, body):
    import urllib.request
    request = urllib.request.Request(url.rstrip("/") + path, method="PUT",
                                     data=json.dumps(body).encode(),
                                     headers={"X-Api-Key": key, "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as response:
        response.read()


def _arr_delete(url, key, path, query):
    import urllib.parse, urllib.request
    request = urllib.request.Request(url.rstrip("/") + path + "?" + urllib.parse.urlencode(query),
                                     method="DELETE", headers={"X-Api-Key": key})
    with urllib.request.urlopen(request, timeout=30) as response:
        response.read()


def quarantine_arr_action(path, cfg=None):
    """After quarantine: optionally delete the file and ask Radarr/Sonarr for a new
    download. Never raises, and never touches a file that changed since quarantine.
    Music/Lidarr files are quarantined only — there is no clean per-file delete."""
    cfg = cfg or load_config()

    def remember(action):
        with db() as con:
            con.execute("UPDATE attempts SET arr_action=? WHERE path=?", (action, path))
        return action

    if not (cfg.get("quarantine", {}) or {}).get("delete_and_redownload"):
        return remember("kept: delete-and-redownload is off")
    with db() as con:
        row = con.execute("SELECT size, mtime FROM attempts WHERE path=? AND state='quarantined'", (path,)).fetchone()
    if not row or not os.path.isfile(path) or not _same_file(path, row):
        return remember("left alone: the file changed since quarantine")
    try:
        import arr_extras, arr_notify
        app, item = arr_extras.find_item(path)
        if not app:
            return remember("kept: no Radarr/Sonarr item owns this file")
        url, key = arr_notify.api_key(cfg, app), cfg["arr"][app]["url"]
        if not url or not key:
            return remember(f"kept: {app} isn't set up")
        if app == "radarr":
            # Whole movie (one file unit): delete through Radarr, do NOT block
            # re-adding it, then monitor and search for a fresh copy.
            _arr_delete(url, key, f"/api/v3/movie/{item['id']}",
                        {"deleteFiles": "true", "addImportExclusion": "false"})
            _arr_put(url, key, "/api/v3/movie/editor", {"movieIds": [item["id"]], "monitored": True})
            arr_notify.call(url, key, "command", {"name": "MoviesSearch", "movieIds": [item["id"]]})
        else:  # sonarr: delete only this episode file (never the whole series), then search again
            if path in claimed_paths() or not in_watch_folders(path):
                return remember("left alone: file is being encoded or outside watch folders")
            os.remove(path)
            _arr_put(url, key, "/api/v3/series/editor", {"seriesIds": [item["id"]], "monitored": True})
            arr_notify.call(url, key, "command", {"name": "SeriesSearch", "seriesId": item["id"]})
        with db() as con:
            con.execute("DELETE FROM queue WHERE path=?", (path,))
            con.execute("DELETE FROM files WHERE path=?", (path,))
        log_line(f"Quarantined {path}: deleted and asked {app} to download it again")
        return remember(f"{app}: deleted, monitored and search requested")
    except Exception as error:
        return remember(f"arr failed, file kept: {str(error)[:160]}")


def waiting_for_season(path, added, cfg):
    """Settings → Sonarr → wait for whole seasons: hold an episode while Sonarr's queue still has more of
    the same season coming, but never longer than season_wait_hours after it was queued."""
    if not cfg["arr"].get("wait_for_season", True):
        return False
    if time.time() - (added or 0) > float(cfg["arr"].get("season_wait_hours", 24)) * 3600:
        return False
    try:
        import arr_extras
        return arr_extras.season_still_arriving(path)
    except Exception:
        return False


# ---------------------------------------------------------------- scans ---
def video_files(folders, music=True):
    """Every file under folders that macenc can encode: video files, and (since 1.43.0) music
    files too — music folders are handled by features/music.py and encode.sh re-encodes them to Opus."""
    for root in folders:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [folder_name for folder_name in dirnames if not folder_name.startswith(".")]
            for file_name in filenames:
                if file_name.startswith("."):
                    continue
                if VIDEO_EXT.search(file_name) or (music and MUSIC_EXT.search(file_name)):
                    yield os.path.join(dirpath, file_name)


def quick_scan():
    """Queue files added or changed since the last scan (catches new downloads and
    Radarr/Sonarr replacing a file we already encoded). Returns the number queued."""
    cfg = load_config()
    paths = list(video_files(watch_folders(cfg, ("movies", "tv"))))   # music files are queued by the Music feature
    with db() as con:
        follow_moved_files(con, cfg, paths)   # first, or a moved encode of ours would be queued as a new file (1.65.0)
        done = read_done()
        last = float(meta_get(con, "last_scan", 0) or 0)
        if not last:
            mark = STATE / "last-scan"
            last = mark.stat().st_mtime if mark.exists() else time.time() - 86400
        started, queued_count = time.time(), 0
        for path in paths:
            try:
                info = os.stat(path)
            except OSError:
                continue
            if info.st_mtime <= last:
                continue
            if path in done and done[path][1] == info.st_size:
                continue                              # this is our own encode
            last_seen = con.execute("SELECT size, mtime, verdict FROM files WHERE path=?", (path,)).fetchone()
            if (last_seen and last_seen[2] == "small" and last_seen[0] == info.st_size
                    and abs((last_seen[1] or 0) - info.st_mtime) < 1):
                continue                              # already checked since it changed: not worth encoding
            queued_count += add_to_queue(con, path, "changed" if path in done else "scan")
        meta_set(con, "last_scan", started)
    (STATE / "last-scan").touch()
    return queued_count


def remember_checked_small(path):
    """Note that a file was checked and isn't worth encoding (already small, Dolby Vision, ...), with
    its size and time, so the hourly scan doesn't queue it again. A newer copy has another size or
    time, so it is still checked when Radarr/Sonarr replace it."""
    try:
        info = os.stat(path)
    except OSError:
        return
    with db() as con:
        con.execute("INSERT OR REPLACE INTO files VALUES(?,?,?,?,?)",
                    (path, info.st_size, info.st_mtime, "small", time.time()))


def video_length(path):
    """Length in seconds of the main video track, or None if it can't be read.

    encode.sh compares this for the original and the new file. It deliberately ignores the
    length of the whole file: that is the longest of all tracks, and a subtitle track that
    runs a few seconds past the end (common on Blu-ray rips) would make a perfect encode look
    too short whenever that subtitle isn't kept."""
    try:
        result = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                                 "stream=codec_type,duration:stream_tags=DURATION:stream_disposition=attached_pic:format=duration",
                                 "-of", "json", path],
                                capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        info = json.loads(result.stdout or "{}")
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None

    def seconds(text):
        """'5970.976' or '01:39:30.965000000' -> seconds; None if neither."""
        text = str(text or "").strip()
        try:
            if ":" in text:
                hours, minutes, secs = text.split(":")
                return int(hours) * 3600 + int(minutes) * 60 + float(secs)
            return float(text)
        except ValueError:
            return None

    for stream in info.get("streams", []):
        if stream.get("codec_type") != "video" or stream.get("disposition", {}).get("attached_pic"):
            continue                       # skip audio/subtitles and cover-art pictures
        # MP4/M2TS store the length on the track; MKV stores it in a DURATION tag
        length = seconds(stream.get("duration")) or seconds((stream.get("tags") or {}).get("DURATION"))
        if length:
            return length
        break
    return seconds(info.get("format", {}).get("duration"))   # last resort: the whole file's length


def music_length(path):
    """Length in seconds of a music file, or None if it can't be read."""
    try:
        result = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                 "-of", "json", path],
                                capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        info = json.loads(result.stdout or "{}")
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None
    try:
        return float(info["format"]["duration"])
    except (KeyError, TypeError, ValueError):
        return None


def music_preset(cfg=None):
    """(bitrate, min_saving %, container, encoder) for the format and bitrate chosen on Settings → Music
    (features/music.py). The default is Opus at 192k. FLAC is lossless: its bitrate is not used.
    A lower bitrate must win more to be worth it, because the listener gives more up for it."""
    cfg = cfg or load_config()
    section = cfg.get("music") or {}
    music_format = section.get("format") if section.get("format") in MUSIC_FORMATS else "opus"
    bitrate = section.get("bitrate") if section.get("bitrate") in MUSIC_BITRATES else "192k"
    encoder, container, lossless = MUSIC_FORMATS[music_format]
    kbps = int(bitrate.rstrip("k"))
    if lossless:
        min_saving = 10
    else:
        min_saving = 30 if kbps <= 128 else 20 if kbps <= 192 else 15
    return bitrate, min_saving, container, encoder


def music_args(cfg=None, source_channels=None):
    """The ffmpeg audio options for a music encode, from Settings → Encoding → Music (1.45.0):
    encoder and bitrate (none for FLAC: lossless, it takes a compression level instead), plus the
    sample rate and channels when they are not "keep". encode.sh adds -vn and the tags.
    source_channels (1.48.1): the source's channel count, when encode.sh has probed it. A
    multichannel source is downmixed to stereo for Opus and MP3, which are stereo formats here;
    without -ac, a 5.1(side) source fails with "Invalid channel layout 5.1(side) for specified
    mapping family -1". AAC and FLAC keep multichannel sources as they are."""
    cfg = cfg or load_config()
    section = cfg.get("music") or {}
    bitrate, min_saving, container, encoder = music_preset(cfg)
    args = ["-c:a", encoder]
    if encoder == "flac":
        level = str(section.get("flac_level", "8"))
        args += ["-compression_level", level if level in MUSIC_FLAC_LEVELS else "8"]
    else:
        args += ["-b:a", bitrate]
    sample_rate = str(section.get("sample_rate", "keep"))
    if sample_rate in MUSIC_SAMPLE_RATES and sample_rate != "keep" and not (encoder == "libopus" and sample_rate != "48000"):
        args += ["-ar", sample_rate]          # (Opus only plays at 48 kHz: 44.1 kHz is left to it)
    channels = section.get("channels", "keep")
    if channels in ("stereo", "mono"):
        args += ["-ac", "2" if channels == "stereo" else "1"]
    elif channels == "keep" and encoder in ("libopus", "libmp3lame") and isinstance(source_channels, int) and source_channels > 2:
        args += ["-ac", "2"]          # downmix a 5.1/7.1 source: Opus and MP3 are stereo here (1.48.1)
    if encoder == "aac":
        args += ["-movflags", "+faststart"]
    elif encoder == "libmp3lame":
        args += ["-id3v2_version", "3"]       # ID3v2.3: the tag version the most players read
    return args


def probe_verdict(path):
    """Run check.py: returns ("ok", res, hdr, kbps) or ("skip", reason)."""
    try:
        out = subprocess.run([sys.executable, "-I", str(APP / "check.py"), path],
                             capture_output=True, text=True, timeout=180, stdin=subprocess.DEVNULL).stdout.strip()
    except subprocess.TimeoutExpired:
        return ("skip", "probe timed out")
    if not out or out.startswith("SKIP"):
        return ("skip", out.split("\t", 1)[1] if "\t" in out else "unreadable")
    res, hdr, kbps = (out.split("\t") + ["", "", "0"])[:3]
    return ("ok", res, hdr, kbps)


def seed_file_cache(con):
    """First full rescan: the original library survey already judged every file, so
    record those instead of probing thousands of files again."""
    if meta_get(con, "seeded"):
        return
    backlog_paths = {c["path"] for c in read_candidates()}
    try:
        lines = (DATA / "library-encodings.tsv").read_text(errors="replace").splitlines()[1:]
    except FileNotFoundError:
        lines = []
    for line in lines:
        fields = line.split("\t")
        if len(fields) < 10 or not fields[0].isdigit():
            continue
        path, size = fields[9], int(fields[0])
        try:
            info = os.stat(path)
        except OSError:
            continue
        if info.st_size == size:
            con.execute("INSERT OR REPLACE INTO files VALUES(?,?,?,?,?)",
                        (path, size, info.st_mtime, "backlog" if path in backlog_paths else "small", time.time()))
    meta_set(con, "seeded", 1)
    con.commit()


def _on_separate_mount(folder):
    """True when folder lives on a mounted filesystem (its drive is mounted), not the root one.
    Walks up from the folder: the first ancestor on a different device is a mount boundary."""
    try:
        device = os.stat(folder).st_dev
    except OSError:
        return False
    parent = os.path.dirname(os.path.normpath(folder))
    while True:
        try:
            if os.stat(parent).st_dev != device:
                return True
        except OSError:
            return False
        if parent == "/":
            return False
        parent = os.path.dirname(parent)


def is_offline(folder):
    """True for a watch folder whose drive looks unmounted: its files must never count as deleted or moved.
    That is a folder that is missing, or empty on the root filesystem (its mountpoint is just an empty
    directory there). An empty folder on a mounted drive (e.g. an overflow root folder with nothing in it
    yet) is fine. Looks at the folder itself, not at the files a rescan found: those are only ever
    videos, so music folders must not be judged by them (1.54.1)."""
    try:
        entries = os.listdir(folder)
    except OSError:
        return True
    return not entries and not _on_separate_mount(folder)


def _rename_in_tsv(file, column, moves):
    """Change old paths to new ones in one column of a .tsv record file (None: drop the line). Workers append to these files
    while we run, so start again if the file changed between reading it and replacing it."""
    for _ in range(5):
        try:
            before = file.stat()
            lines = file.read_text(errors="surrogateescape").split("\n")
        except FileNotFoundError:
            return
        kept = []
        for line in lines:
            fields = line.split("\t")
            if line and len(fields) > column and fields[column] in moves:
                fields[column] = moves[fields[column]]
                if fields[column] is None:
                    continue
                line = "\t".join(fields)
            kept.append(line)
        if kept == lines:
            return
        temp_file = file.with_suffix(".moved.tmp")
        temp_file.write_text("\n".join(kept), errors="surrogateescape")
        temp_file.chmod(before.st_mode & 0o777)
        now = file.stat()
        if (now.st_size, now.st_mtime_ns) == (before.st_size, before.st_mtime_ns):
            temp_file.replace(file)
            return
        temp_file.unlink()
    raise OSError(f"{file.name} kept changing, moved files are followed at the next scan")


def follow_moved_files(con, cfg, paths):
    """Videos that were moved to another folder (e.g. a show given a new root folder in Sonarr): point
    their records at the new place, so they don't count as deleted and our own encodes aren't encoded
    again. A move is a known file that is gone, while exactly one file with the same name and exact size
    exists elsewhere (two or more: can't tell which, so leave it alone). Files on an unmounted drive are
    never looked at. `paths`: the video files on disk now. Returns {old path: new path}."""
    folders = watch_folders(cfg, ("movies", "tv"))
    offline = [f for f in folders if is_offline(f)]
    on_disk, done, claimed = set(paths), read_done(), claimed_paths()
    rows = {row[0]: row[1:] for row in con.execute("SELECT path, size, mtime, verdict, checked FROM files")}

    def gone(path):
        return (path not in on_disk and path not in claimed and any(path.startswith(f + "/") for f in folders)
                and not any(path.startswith(f + "/") for f in offline) and not os.path.exists(path))

    def stem(path):                        # without extension: an encode turns Film.mp4 into Film.mkv
        return os.path.splitext(os.path.basename(path))[0]
    gone_done = {path for path in done if gone(path)}
    gone_rows = {path for path in rows if gone(path)}
    if not gone_done and not gone_rows:
        return {}
    wanted, places = {stem(path) for path in gone_done | gone_rows}, {}
    for path in on_disk:
        if stem(path) not in wanted or path in claimed:
            continue
        try:
            sizes = {os.path.getsize(path)}
        except OSError:
            continue
        if path in done and done[path][1] in sizes:
            sizes.add(done[path][0])       # moved first and encoded since: the record has the original's size
        for size in sizes:
            places.setdefault((stem(path), size), set()).add(path)

    def new_place(path, size):
        found = places.get((stem(path), size), ())
        return next(iter(found)) if len(found) == 1 else None

    done_moves, moves, taken = {}, {}, set(done)
    for path in gone_done:
        target = new_place(path, done[path][1])
        # one record per file: a place that already has its own (or was just given one) keeps it
        if target and target not in taken:
            done_moves[path] = target
            taken.add(target)
    for path in gone_rows:
        target = new_place(path, rows[path][0]) or done_moves.get(path) or \
            done_moves.get(os.path.splitext(path)[0] + ".mkv")
        if target:
            moves[path] = target
    if not done_moves and not moves:
        return {}

    everything = {**moves, **done_moves}
    encoded = taken
    skipped, backlog = read_skipped(), {item["path"] for item in read_candidates()}
    try:
        _rename_in_tsv(DONE, 0, done_moves)
        _rename_in_tsv(DATA / "originals.tsv", 0, done_moves)
        # a file already listed at its new place (or encoded, for the backlog) only loses its old line
        _rename_in_tsv(SKIPPED, 0, {old: None if new in skipped else new for old, new in moves.items()})
        _rename_in_tsv(CANDIDATES, 3, {old: None if new in backlog or new in encoded else new
                                       for old, new in moves.items()})
    except OSError as e:
        log_line(f"Moved files not followed yet: {e}")      # the next scan finds the same moves again
        return {}
    for old, new in everything.items():
        if old in rows:
            size, _, verdict, checked = rows[old]
            info = os.stat(new) if os.path.exists(new) else None
            # Keep what we knew, so it isn't probed again. Not for a "backlog" file that isn't in the
            # backlog: it would then look checked and never be offered.
            if info and info.st_size == size and (verdict == "small" or (verdict == "done" and new in encoded)
                                                  or (verdict == "backlog" and old in backlog)):
                con.execute("INSERT OR IGNORE INTO files VALUES(?,?,?,?,?)", (new, size, info.st_mtime, verdict, checked))
            con.execute("DELETE FROM files WHERE path=?", (old,))
        if new not in encoded:
            con.execute("UPDATE OR IGNORE queue SET path=? WHERE path=?", (new, old))
        con.execute("DELETE FROM queue WHERE path=?", (old,))
        for table in ("attempts", "quality_scores"):
            con.execute(f"UPDATE OR IGNORE {table} SET path=? WHERE path=?", (new, old))
        log_line(f"MOVED {old} -> {new}")
    con.commit()
    return everything


def cleanup_missing(con, cfg, found, cands, done, summary):
    """Files macenc knew about that are gone from disk (deleted by hand, or replaced under a new name):
    remove them from the queue and scan records, ask Radarr/Sonarr and Plex to rescan their folders.
    Returns the set of vanished paths (their backlog lines are dropped by the caller)."""
    # Music folders too: their files are in the queue and the files table, so a music file deleted
    # from disk would stay in the queue for ever and be offered to a worker that finds no file there.
    folders = watch_folders(cfg, ("movies", "tv", "music"))
    offline = [f for f in folders if is_offline(f)]
    summary["offline_folders"] = offline

    def watched(path):
        return any(path.startswith(f + "/") for f in folders) and not any(path.startswith(f + "/") for f in offline)

    known = {r[0] for r in con.execute("SELECT path FROM files")} | set(cands) | \
            {r[0] for r in con.execute("SELECT path FROM queue")}
    claimed = claimed_paths()
    missing = []
    for path in known:
        if path in found or not watched(path) or path in claimed or os.path.exists(path):
            continue
        new_name = os.path.splitext(path)[0] + (".opus" if MUSIC_EXT.search(path) else ".mkv")
        if (path in done or new_name in done) and os.path.exists(new_name):
            continue                       # our own encode turned it into .mkv/.opus (e.g. "Film.MKV" or a music file)
        missing.append(path)
    missing.sort()
    limit = int(cfg["scan"].get("cleanup_limit", 20))
    summary["vanished"], summary["deleted"], summary["replaced"] = len(missing), [], 0
    if not missing:
        return set()
    if len(missing) > limit:
        summary["cleanup_held"] = (f"{len(missing)} files vanished at once (limit {limit}), so nothing was cleaned up. "
                                   "If a drive is unmounted, mount it; if you really deleted them, raise the limit in "
                                   "config.json (scan.cleanup_limit) and rescan.")
        log_line(f"CLEANUP HELD: {len(missing)} files missing (limit {limit}), e.g. {missing[0]}")
        return set()
    like = [(path,) for path in missing]
    con.executemany("DELETE FROM queue WHERE path=?", like)
    con.executemany("DELETE FROM files WHERE path=?", like)
    folders_hit = {}
    for path in missing:
        folder = os.path.dirname(path)
        still = any((VIDEO_EXT.search(n) or MUSIC_EXT.search(n)) for n in os.listdir(folder)) if os.path.isdir(folder) else False
        folders_hit.setdefault(folder, still)
        if still:
            summary["replaced"] += 1
            log_line(f"GONE (replaced by another file) {path}")
        else:
            summary["deleted"].append(path)
            log_line(f"DELETED OUTSIDE MACENC {path}")
    try:
        import arr_notify
        for msg in arr_notify.notify_many(list(folders_hit)):
            log_line(msg)
    except Exception as e:
        log_line(f"radarr/sonarr rescan failed: {e}")
    for folder in folders_hit:
        try:
            msg = plex_refresh(os.path.join(folder, "x"), cfg)
            if msg:
                log_line(msg)
        except Exception as e:
            log_line(f"plex: {e}")
    summary["deleted"] = summary["deleted"][:50]
    return set(missing)


def log_line(msg):
    with open(LOG, "a") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S") + f" [scan] {msg}\n")


def full_rescan(progress=None):
    """Walk every watch folder:
      - new files worth encoding go to the backlog (candidates.tsv)
      - files we encoded that have changed since (Radarr/Sonarr replaced them) go to the queue
      - backlog files that changed are checked again
      - backlog lines for files we already encoded are dropped (1.37.1)
    progress(dict) is called as it goes. Returns a summary dict."""
    cfg = load_config()
    summary = {"files": 0, "checked": 0, "new_backlog": 0, "requeued": 0, "dropped": 0,
               "stale_backlog": 0, "missing_backlog": 0, "started": time.time()}
    report = progress or (lambda s: None)
    con = db()
    try:
        import_inbox(con)
        seed_file_cache(con)
        # video files only: music folders belong to features/music.py. Recording a music file in the
        # files table from here would claim it was checked without its size ever being looked at.
        paths = list(video_files(watch_folders(cfg, ("movies", "tv")), music=False))
        summary["total"] = len(paths)
        # Before anything is judged as new or missing (1.65.0), so the records below are the updated ones
        summary["moved"] = len(follow_moved_files(con, cfg, paths))
        done, skipped = read_done(), read_skipped()
        cands = {item["path"]: item for item in read_candidates()}
        known = {row[0]: row[1:] for row in con.execute("SELECT path, size, mtime, verdict FROM files")}
        new_lines, drop = [], set()
        for i, path in enumerate(paths, 1):
            summary["files"] = i
            if i % 50 == 0:
                report(dict(summary, current=path))
                con.commit()
            try:
                info = os.stat(path)
            except OSError:
                continue
            if path in done:
                con.execute("INSERT OR IGNORE INTO files VALUES(?,?,?,?,?)",   # remembered, so a later delete is noticed
                            (path, info.st_size, info.st_mtime, "done", time.time()))
                if path in cands:
                    drop.add(path)                      # 1.37.1: we encoded it, so it is not a candidate any more
                    summary["stale_backlog"] += 1
                if info.st_size != done[path][1]:          # not our encode any more
                    summary["requeued"] += add_to_queue(con, path, "changed")
                continue
            if path in skipped:
                continue
            last_seen = known.get(path)
            # No music branch here: full_rescan only walks video files, so a music file is reached
            # either through "done" above (we encoded it) or not at all. The music files themselves
            # are queued by features/music.py, which is the only thing that knows their thresholds.
            # 1.37.1: a file is only "unchanged since last look" when its size AND time still match what was
            # recorded. The old check also skipped anything already marked backlog, which froze the list:
            # after an encode the file is smaller, but its recorded row still said "backlog", so it was
            # never looked at again and stayed in candidates.tsv for ever.
            if last_seen and last_seen[0] == info.st_size and abs((last_seen[1] or 0) - info.st_mtime) < 1:
                continue                              # nothing about it changed: leave it alone
            verdict = probe_verdict(path)
            summary["checked"] += 1
            con.execute("INSERT OR REPLACE INTO files VALUES(?,?,?,?,?)",
                        (path, info.st_size, info.st_mtime, "backlog" if verdict[0] == "ok" else "small", time.time()))
            if verdict[0] == "ok" and path not in cands:
                new_lines.append(f"{verdict[1]}\t{verdict[2]}\t{verdict[3]}\t{path}")
                summary["new_backlog"] += 1
            elif verdict[0] != "ok" and path in cands:
                drop.add(path)                           # replaced by a small file: nothing to do
        gone = cleanup_missing(con, cfg, set(paths), cands, done, summary) if cfg["scan"].get("cleanup", True) else set()
        drop |= gone
        summary["missing_backlog"] = sum(1 for item in cands if not os.path.exists(item) and item not in done and item not in gone)
        if new_lines or drop:
            keep = [line for line in CANDIDATES.read_text(errors="replace").splitlines()
                    if line.split("\t")[-1] not in drop]      # 1.37.1: also clears lines for files we encoded
            temp_file = CANDIDATES.with_suffix(".tmp")
            temp_file.write_text("\n".join(keep + new_lines) + "\n")
            temp_file.replace(CANDIDATES)
            summary["dropped"] = len(drop)
        meta_set(con, "last_full_rescan", time.time())
        meta_set(con, "last_full_rescan_summary", json.dumps(summary))
        con.commit()
    finally:
        con.close()
    summary["finished"] = time.time()
    report(summary)
    return summary


# ----------------------------------------------------------------- plex ---
def plex_request(cfg, path, params=None, method="GET"):
    query = dict(params or {}, **{"X-Plex-Token": cfg["plex"]["token"]})
    url = cfg["plex"]["url"].rstrip("/") + path + "?" + urllib.parse.urlencode(query)
    request = urllib.request.Request(url, headers={"Accept": "application/xml"}, method=method)
    with urllib.request.urlopen(request, timeout=15) as response:
        return response.read()


PLEX_TV = "https://plex.tv/api/v2"


def _plex_client_id(cfg):
    """A random id for this macenc install, which plex.tv shows under Authorized Devices."""
    if not cfg["plex"].get("client_id"):
        import uuid
        cfg["plex"]["client_id"] = "macenc-" + uuid.uuid4().hex
        save_config(cfg)
    return cfg["plex"]["client_id"]


def plex_tv(cfg, method, path, token=None, params=None):
    headers = {"Accept": "application/json", "X-Plex-Product": "macenc", "X-Plex-Version": VERSION,
               "X-Plex-Client-Identifier": _plex_client_id(cfg), "X-Plex-Device-Name": "macenc on " + os.uname().nodename}
    if token:
        headers["X-Plex-Token"] = token
    url = PLEX_TV + path + ("?" + urllib.parse.urlencode(params) if params else "")
    request = urllib.request.Request(url, method=method, headers=headers, data=b"" if method == "POST" else None)
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.load(response)


def plex_pin_create():
    """Step 1 of "Sign in with Plex": returns the pin and the plex.tv page the user signs in on."""
    cfg = load_config()
    pin = plex_tv(cfg, "POST", "/pins", params={"strong": "true"})
    auth = "https://app.plex.tv/auth#?" + urllib.parse.urlencode(
        {"clientID": cfg["plex"]["client_id"], "code": pin["code"], "context[device][product]": "macenc"})
    return {"id": pin["id"], "code": pin["code"], "auth_url": auth}


def plex_pin_check(pin_id, code):
    """Step 2: once the user has signed in, plex.tv hands over the token; it's saved in config.json."""
    cfg = load_config()
    pin = plex_tv(cfg, "GET", f"/pins/{int(pin_id)}", params={"code": code})
    token = pin.get("authToken")
    if not token:
        return False
    cfg = load_config()
    cfg["plex"]["token"] = token
    save_config(cfg)
    return True


def plex_servers(cfg=None):
    """Plex servers on the signed-in account, with the addresses each can be reached at."""
    cfg = cfg or load_config()
    if not cfg["plex"]["token"]:
        raise ValueError("Sign in with Plex (or paste a token) first.")
    servers = []
    for resource in plex_tv(cfg, "GET", "/resources", cfg["plex"]["token"], {"includeHttps": 1, "includeRelay": 0}):
        if "server" not in (resource.get("provides") or ""):
            continue
        conns = sorted(resource.get("connections") or [], key=lambda connection: (not connection.get("local"), connection.get("relay", False)))
        urls = []
        for connection in conns:
            if connection.get("relay"):
                continue
            if connection.get("local") and connection.get("address") and connection.get("port"):
                urls.append(f"http://{connection['address']}:{connection['port']}")      # plain address on the home network
            urls.append(connection["uri"])
        servers.append({"name": resource.get("name"), "owned": resource.get("owned"), "token": resource.get("accessToken"),
                    "urls": list(dict.fromkeys(urls))})
    return servers


def plex_sections(cfg=None):
    cfg = cfg or load_config()
    root = ET.fromstring(plex_request(cfg, "/library/sections"))
    sections = []
    for directory in root.iter("Directory"):
        sections.append({"key": directory.get("key"), "title": directory.get("title"), "type": directory.get("type"),
                    "locations": [location.get("path") for location in directory.iter("Location")]})
    return sections


def plex_refresh(path, cfg=None):
    """Ask Plex to rescan just the folder holding PATH. Returns a log message."""
    cfg = cfg or load_config()
    if not cfg["plex"]["enabled"] or not cfg["plex"]["token"]:
        return ""
    host_folder = os.path.dirname(path)
    # Plex in Docker sees other paths: try each mapping from pathmap.conf (container=host) too
    candidates = [host_folder] + [container_path + host_folder[len(host_path):] for container_path, host_path in pathmap() if host_folder.startswith(host_path + "/")]
    best = None
    sections = plex_sections(cfg)
    for folder in candidates:
        for section in sections:
            for location in section["locations"]:
                if folder == location or folder.startswith(location.rstrip("/") + "/"):
                    if not best or len(location) > len(best[1]):
                        best = (section, location, folder)
    if not best:
        return f"plex: no library contains {host_folder} (if Plex runs in Docker, add its paths to pathmap.conf)"
    folder = best[2]
    plex_request(cfg, f"/library/sections/{best[0]['key']}/refresh", {"path": folder})
    if cfg["plex"].get("markers", True) and os.path.isfile(path):
        # Plex rescans in the background; analyse the new file once it has had time to notice it
        with db() as con:
            con.execute("INSERT OR REPLACE INTO plex_analyze VALUES(?,?,0)", (path, time.time() + 120))
    return f"plex: rescan requested in \"{best[0]['title']}\" for {os.path.basename(folder)}"


def plex_item_for(path, cfg):
    """Plex's id (ratingKey) for the movie or episode that plays this file, or None."""
    sections = plex_sections(cfg)
    names = [path] + [container_path + path[len(host_path):] for container_path, host_path in pathmap() if path.startswith(host_path + "/")]
    for section in sections:
        if section["type"] not in ("movie", "show"):
            continue
        if not any(name.startswith(location.rstrip("/") + "/") for name in names for location in section["locations"]):
            continue
        listing = ET.fromstring(plex_request(cfg, f"/library/sections/{section['key']}/all",
                                             {"type": 1 if section["type"] == "movie" else 4}))
        for video in listing.iter("Video"):
            if any(part.get("file") in names for part in video.iter("Part")):
                return video.get("ratingKey")
    return None


def plex_busy(cfg):
    """Is Plex analysing something right now (loudness, markers, thumbnails…)? From its /activities list."""
    try:
        activities = ET.fromstring(plex_request(cfg, "/activities"))
    except Exception:
        return False                         # can't tell: the analyse request itself will report the problem
    return any(activity.get("type", "").startswith(("media.generate", "library.analyze", "media.analyze"))
               for activity in activities.iter("Activity"))


def plex_analyze_due():
    """Called every minute by the web service: ask Plex to analyse a new file whose rescan has had time to
    finish. Analysing is what makes Plex look for intro and credit markers again (with its "Generate
    intro/credits markers" settings on); it also measures loudness, which is heavy on the processor.
    So (1.30.0): one file per call, only when Plex isn't analysing anything already, and only in the
    hours of features/plex_schedule.py (hook "plex_analyze_wait"). Returns log messages."""
    cfg = load_config()
    import macenc_features
    if any(isinstance(reason, str) and reason.startswith("waiting")
           for _, reason in macenc_features.run_hook("plex_analyze_wait", cfg)):
        return []
    with db() as con:
        due = con.execute("SELECT path, tries FROM plex_analyze WHERE due <= ? ORDER BY due LIMIT 1", (time.time(),)).fetchall()
    if due and cfg["plex"]["enabled"] and cfg["plex"]["token"] and plex_busy(cfg):
        return []                            # Plex is still busy with the last one: try again next minute
    messages = []
    for path, tries in due:
        try:
            rating_key = plex_item_for(path, cfg) if cfg["plex"]["enabled"] and cfg["plex"]["token"] else None
            if rating_key:
                plex_request(cfg, f"/library/metadata/{rating_key}/analyze", method="PUT")
                messages.append(f"plex: analysing {os.path.basename(path)} (intro/credit markers)")
        except Exception as e:
            rating_key = None
            messages.append(f"plex: analyse of {os.path.basename(path)} failed ({e})")
        with db() as con:
            if rating_key or tries >= 3:
                con.execute("DELETE FROM plex_analyze WHERE path=?", (path,))
            else:                                    # Plex hasn't picked the new file up yet: try again later
                con.execute("UPDATE plex_analyze SET due=?, tries=? WHERE path=?", (time.time() + 600, tries + 1, path))
    return messages


def send_mail(subject, body, cfg=None):
    """Send one email with the daily-mail settings (Settings → Notifications). Raises on failure."""
    import smtplib, ssl
    from email.message import EmailMessage
    mail = (cfg or load_config())["mail"]
    if not mail["host"] or not mail["to"]:
        raise ValueError("Fill in the mail server and the 'send to' address first.")
    message = EmailMessage()
    message["Subject"], message["From"], message["To"] = subject, mail["from"] or mail["username"] or mail["to"], mail["to"]
    message.set_content(body)
    tls_context = ssl.create_default_context()
    if mail["security"] == "ssl":
        smtp = smtplib.SMTP_SSL(mail["host"], mail["port"] or 465, timeout=30, context=tls_context)
    else:
        smtp = smtplib.SMTP(mail["host"], mail["port"] or 587, timeout=30)
        if mail["security"] == "starttls":
            smtp.starttls(context=tls_context)
    with smtp:
        if mail["username"]:
            smtp.login(mail["username"], mail["password"])
        smtp.send_message(message)


# ------------------------------------------------------------------ cli ---
def main(argv):
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "data-dir":                 # for the shell scripts: where settings and data live
        print(DATA)
    elif cmd == "pick":
        print(pick(argv[2], argv[3] if len(argv) > 3 else None, audio_ok="audio" in argv[4:]))
    elif cmd == "add":
        source, paths = argv[2], argv[3:]
        with db() as con:
            count = sum(add_to_queue(con, os.path.realpath(p), source) for p in paths)
        print(f"Queued {count} file(s).")
    elif cmd == "queue":
        items = queue_items()
        for item in items:
            print(f"{item['source']:<9} {item['file']}")
        if not items:
            print("Queue is empty.")
    elif cmd == "queue-count":
        print(len(queue_items()))
    elif cmd == "scan":
        print(f"Scan: queued {quick_scan()} new/changed file(s).")
        # Once a day, also walk the whole library: this is what notices files deleted or renamed
        # outside macenc and drops them from the backlog. Without it they stay listed for ever.
        cfg = load_config()
        with db() as con:
            last_full = float(meta_get(con, "last_full_rescan", 0) or 0)
        if cfg["scan"].get("daily_rescan", True) and time.time() - last_full > 23 * 3600:
            summary = full_rescan()
            log_line(f"Daily full rescan: {summary['files']} files, {summary['new_backlog']} added to the backlog, "
                     f"{summary['requeued']} changed files queued, {summary['dropped']} dropped from the backlog "
                     f"({summary.get('stale_backlog', 0)} of them already encoded)")
            if any_kind(cfg, "encode", "audio_only"):      # and look for files that only need their audio shrunk
                import audio_shrink
                checked, found = audio_shrink.survey()
                if checked:
                    log_line(f"Audio check: {checked} small files looked at, {found} can save space by shrinking only the audio")
        try:                          # Settings → Radarr → stop upgrades after a good encode
            import arr_upgrades
            for message in arr_upgrades.stop_good_enough_upgrades():
                print(message)
        except Exception as e:
            log_line(f"Radarr: stop-upgrades check failed ({e})")
    elif cmd == "rescan":
        summary = full_rescan(lambda summary: print(f"  {summary.get('files')}/{summary.get('total', '?')} files", end="\r", flush=True))
        print(f"\nFull rescan: {summary['files']} files, {summary['checked']} checked, {summary['new_backlog']} added to the backlog, "
              f"{summary['requeued']} changed files queued, {summary['dropped']} dropped from the backlog "
              f"({summary.get('stale_backlog', 0)} of them already encoded), {summary['moved']} moved files followed.")
    elif cmd == "plex-refresh":
        try:
            msg = plex_refresh(argv[2])
        except Exception as e:
            msg = f"plex: refresh failed ({e})"
        if msg:
            print(msg)
    elif cmd == "quality":            # quality RES HDR(0/1) [WORKER] -> "CQ MAXRATE MIN_SAVING CODEC"
        cfg = load_config()
        if len(argv) > 5:             # the file itself: a TV episode may have its own settings (1.45.0)
            cfg = config_for(argv[5], cfg)
        animated = False
        if len(argv) > 5:             # the file itself: is it animation? (Settings → Encoding → Animation)
            try:
                import arr_extras
                animated = arr_extras.is_animation(argv[5])
            except Exception:
                animated = False
        cq, max_rate_mbps = quality(argv[2], argv[3] == "1", cfg, animated)
        style = "animation" if animated else "normal"
        level = title_choice(argv[5], cfg) if len(argv) > 5 else None
        if level:                     # quality chosen for this title on its details page (1.29.0)
            title_cfg = dict(cfg, encode=dict(cfg["encode"], preset=level))
            cq, max_rate_mbps = quality(argv[2], argv[3] == "1", title_cfg, animated and level == "smaller")
            style = {"quality": "title-best", "smaller": "title-smaller"}[level] + ("+animation" if animated and level == "smaller" else "")
        codec = codec_for(argv[4], cfg) if len(argv) > 4 else "hevc"
        if codec == "av1":
            cq, max_rate_mbps = av1_quality(cq, max_rate_mbps)
        # the 4th value only when asked with a worker name: an encode.sh from before 1.19.0 that is
        # still running reads exactly three values
        # (1.20.0 asks with the file too and gets a 5th value; older ones get what they expect)
        print(int(cq), f"{int(float(max_rate_mbps) * 1000)}k", int(cfg["encode"]["min_saving"]),
              *([codec] if len(argv) > 4 else []), *([style] if len(argv) > 5 else []))
    elif cmd == "keep-original":      # keep-original SOURCE FINAL NEW_SIZE: encode.sh, instead of deleting the original
        import macenc_features        # exit 0 = a feature moved it away (features/keep_originals.py); 1 = delete it
        cfg = load_config()
        for feature_name, held in macenc_features.run_hook("keep_original", argv[2], argv[3], argv[4], cfg):
            if held and os.path.isabs(str(held)) and not os.path.exists(argv[2]):
                sys.exit(0)
            if isinstance(held, str) and not os.path.isabs(held):
                log_line(f"keep original: {held}")             # a feature's error text
        sys.exit(1)
    elif cmd == "before-replace":     # before-replace ENCODED SOURCE FINAL: every feature's before_replace hook (log lines)
        import macenc_features
        for feature_name, lines in macenc_features.run_hook("before_replace", argv[2], argv[3], argv[4], load_config()):
            for line in ([lines] if isinstance(lines, str) else lines or []):
                print(line)
    elif cmd == "encoder-preset":     # encoder-preset -> "p5 qres": NVENC preset + multipass (features/speed.py)
        try:
            import macenc_features
            macenc_features.all_features()                          # loads features/*.py
            print(sys.modules["macenc_feature_speed"].encoder_preset(load_config()))
        except Exception:
            print("p5 qres")
    elif cmd == "video-length":       # video-length FILE -> seconds (empty if unreadable)
        length = video_length(argv[2])
        print(f"{length:.3f}" if length else "")
    elif cmd in ("music-preset", "music-encoder"):
        # music-preset -> "BITRATE MIN_SAVING CONTAINER"; music-encoder -> the ffmpeg audio encoder (encode.sh).
        # Two commands, not one longer line: an encode.sh that is already running (bash keeps the old
        # script while it works) reads exactly three words from music-preset. (1.44.0)
        cfg = load_config()
        import macenc_features
        macenc_features.all_features()                          # the music defaults live in features/music.py
        bitrate, min_saving, container, encoder = music_preset(cfg)
        print(encoder if cmd == "music-encoder" else f"{bitrate} {min_saving} {container}")
    elif cmd == "music-args":         # music-args [SOURCE_CHANNELS] -> ffmpeg audio options, one per line (encode.sh 1.45.0+)
        cfg = load_config()
        import macenc_features
        macenc_features.all_features()                          # the music defaults live in features/music.py
        source_channels = None
        if len(argv) > 2:
            try:
                source_channels = int(argv[2])
            except ValueError:
                source_channels = None                         # no usable hint: keep the old behaviour
        print("\n".join(music_args(cfg, source_channels)))
    elif cmd == "music-length":       # music-length FILE -> seconds (empty if unreadable)
        length = music_length(argv[2])
        print(f"{length:.3f}" if length else "")
    elif cmd == "checked-small":      # checked-small FILE: encode.sh found it not worth encoding
        remember_checked_small(argv[2])
    elif cmd == "record-failure":     # record-failure FILE REASON -> "retry" or "quarantine" (encode.sh 1.49.0+)
        print(record_failure(argv[2], " ".join(argv[3:])))
    elif cmd == "quarantine-arr":     # quarantine-arr FILE -> delete + ask Radarr/Sonarr again, if switched on (1.49.0+)
        print(quarantine_arr_action(argv[2]))
    elif cmd == "setting":            # setting SECTION.NAME [FILE] -> one value from the settings (encode.sh)
        value = config_for(argv[3]) if len(argv) > 3 else load_config()
        for part in argv[2].split("."):
            value = value.get(part, "") if isinstance(value, dict) else ""
        print(value)
    elif cmd == "worker-env":
        print(worker_env(argv[2]))
    elif cmd == "shell-workers":
        print(shell_workers())
    elif cmd == "folders":
        print("\n".join(watch_folders(cfg := load_config(), ("movies", "tv", "music"))))
    elif cmd == "temp-min-free":       # temp-min-free -> "PAUSE_GB RESUME_GB", or nothing when off (encode.sh 1.51.0+)
        cfg = load_config()
        import macenc_features
        macenc_features.all_features()                          # the temp-guard defaults live in features/temp_guard.py
        section = cfg.get("temp_guard", {}) or {}
        if not section.get("enabled", True):
            print()
            return
        try:
            pause_at = int(section.get("min_free_gb", 20))
            resume_at = pause_at + int(section.get("resume_margin_gb", 10))
        except (TypeError, ValueError):
            pause_at, resume_at = 20, 30
        print(f"{pause_at} {resume_at}")
    else:
        print(__doc__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
