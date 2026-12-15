"""Thumbnails without Radarr/Sonarr (1.34.0): posters for files that Radarr and Sonarr don't know about
(or when they aren't set up at all). Plex isn't needed either.

For each file, the first of these that works is used:
  1. artwork next to the file: "<file name>-poster.jpg", or poster / folder / cover / show / movie .jpg/.png in
     the file's folder or up to 2 folders above it (never above the top of its watch folder)
  2. cover art inside the file (an MKV picture attachment or an MP4 cover)
  3. TMDB (themoviedb.org), only when you paste a TMDB key: the title and year are guessed from the folder and
     file name, and the poster plus some movie info (title, year, overview, rating) are saved
  4. a picture from the video itself, about 10 % in (with the processor at low priority, never the GPU)

Nothing is made until you choose where to keep the thumbnails and movie info (the dashboard asks once;
also Settings → Library). In that folder:
  files/<key>.json      what was found for one file (key = first 16 letters of the md5 of its path)
  art/<art>.img         the full-size picture; <art> is shared, so all episodes of a show use one poster
  art/<art>-<width>.png the thumbnail sizes the dashboard asks for
  tmdb/<md5>.json       a TMDB answer, so each title is looked up only once
Nothing found is remembered for a day, then tried again.
"""
import hashlib, json, os, re, subprocess, threading, time, urllib.parse, urllib.request

from macenc_features import Feature, Raw

POSTER_NAMES = ("poster", "folder", "cover", "show", "movie")
PICTURE_EXT = (".jpg", ".jpeg", ".png")
RETRY_AFTER = 86400                      # "nothing found" is tried again after a day
TMDB_API = "https://api.themoviedb.org/3"
TMDB_IMAGES = "https://image.tmdb.org/t/p/w500"
HDR_FILTER = ("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=tonemap=hable:desat=0,"
              "zscale=t=bt709:m=bt709:r=tv,format=yuv420p,")   # same as compare.py: HDR looks right as a JPEG

_make_lock = threading.Lock()            # one thumbnail at a time, so a full queue doesn't start 50 ffmpegs
_paths = {}                              # key → file path, filled by the file_poster hook
_state = {"tmdb_error": "", "tonemap": None}


# --------------------------------------------------------------- helpers ---
def settings(cfg=None):
    import macenc_core as core
    cfg = cfg or core.load_config()
    return {**FEATURE.defaults, **(cfg.get("local_posters") or {})}


def default_folder():
    import macenc_core as core
    return core.DATA / "thumbnails"


def store(cfg=None):
    """The chosen folder, or None while nobody has chosen one yet (then nothing is written)."""
    folder = settings(cfg).get("folder") or ""
    return folder if folder and os.path.isdir(folder) else None


def key_for(path):
    return hashlib.md5(path.encode()).hexdigest()[:16]


def md5(text):
    return hashlib.md5(text.encode()).hexdigest()


def read_json(path, empty=None):
    try:
        with open(path) as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return empty


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temp_path = f"{path}.{os.getpid()}.tmp"
    with open(temp_path, "w") as handle:
        json.dump(data, handle, indent=1)
    os.replace(temp_path, path)


def can_tonemap():
    if _state["tonemap"] is None:
        try:
            output = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True, timeout=20).stdout
            _state["tonemap"] = " zscale " in output and " tonemap " in output
        except (OSError, subprocess.SubprocessError):
            _state["tonemap"] = False
    return _state["tonemap"]


def probe(path):
    """ffprobe's streams and format of a file, or {} if it can't be read."""
    try:
        result = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", path],
                                capture_output=True, text=True, timeout=60)
        return json.loads(result.stdout or "{}")
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


# ------------------------------------------------------ 1. artwork nearby ---
def watch_top(path, cfg):
    """The watch folder this file is in ('' if none)."""
    import macenc_core as core
    for folder in core.watch_folders(cfg):
        if path.startswith(folder + "/"):
            return folder
    return ""


def artwork_nearby(path, cfg):
    """A poster picture next to the file or up to 2 folders above it, or None."""
    folder, stem = os.path.dirname(path), os.path.splitext(os.path.basename(path))[0]
    for ext in PICTURE_EXT:                                    # "<file name>-poster.jpg" is the most exact
        candidate = os.path.join(folder, f"{stem}-poster{ext}")
        if os.path.isfile(candidate):
            return candidate
    top = watch_top(path, cfg)
    for _level in range(3):
        if top and folder == top:                             # a picture at the top would be for the whole library
            break
        try:
            names = {name.lower(): name for name in os.listdir(folder)}
        except OSError:
            break
        for base in POSTER_NAMES:
            for ext in PICTURE_EXT:
                if base + ext in names:
                    return os.path.join(folder, names[base + ext])
        parent = os.path.dirname(folder)
        if parent == folder or not top:
            break
        folder = parent
    return None


# --------------------------------------------------- 2. cover in the file ---
def cover_inside(path, out_file):
    """Copy an MKV picture attachment or an MP4 cover into out_file. True if there was one."""
    streams = probe(path).get("streams", [])
    attachments = [s for s in streams if s.get("codec_type") == "attachment"
                   and str((s.get("tags") or {}).get("mimetype", "")).startswith("image/")]
    attachments.sort(key=lambda s: 0 if re.search(r"cover|poster", str((s.get("tags") or {}).get("filename", "")), re.I) else 1)
    if attachments:
        index = attachments[0]["index"]
        # ffmpeg complains "no output file" after dumping, so its exit code is ignored; the file is what counts
        subprocess.run(["nice", "-n", "15", "ffmpeg", "-v", "quiet", "-y", f"-dump_attachment:{index}", out_file, "-i", path],
                       capture_output=True, timeout=60)
        return os.path.isfile(out_file) and os.path.getsize(out_file) > 0
    pictures = [s for s in streams if s.get("codec_type") == "video" and (s.get("disposition") or {}).get("attached_pic")]
    if pictures:
        subprocess.run(["nice", "-n", "15", "ffmpeg", "-v", "error", "-y", "-i", path, "-map", f"0:{pictures[0]['index']}",
                        "-frames:v", "1", "-c:v", "png", "-f", "image2", out_file], capture_output=True, timeout=60)
        return os.path.isfile(out_file) and os.path.getsize(out_file) > 0
    return False


# ------------------------------------------------------------------ 3. TMDB ---
SEASON_FOLDER = re.compile(r"^(season|series|staffel|saison)\s*\d+$|^specials$", re.I)
EPISODE = re.compile(r"[Ss](\d{1,2})[ ._-]?[Ee](\d{1,3})|\b(\d{1,2})x(\d{2})\b")
YEAR = re.compile(r"[\s.(\[_-]((?:19|20)\d{2})(?=[\s.)\]_-]|$)")
TMDB_TAG = re.compile(r"[\[{]tmdb(?:id)?[-=](\d+)[\]}]", re.I)


def clean_title(text):
    """'The.Matrix.1999.1080p.BluRay' → ('The Matrix', 1999)."""
    text = TMDB_TAG.sub(" ", text)
    if " " not in text.strip():
        text = text.replace(".", " ").replace("_", " ")
    year = None
    # the LAST year-like number that isn't the very start: "1917 (2019)" → 2019, "Blade Runner 2049 2017" → 2017
    matches = [match for match in YEAR.finditer(" " + text) if match.start() > 0]
    if matches:
        year = int(matches[-1].group(1))
        text = (" " + text)[:matches[-1].start()]
    text = re.sub(r"[\[{][^\]}]*[\]}]", " ", text)                 # [imdbid-tt…], {edition-…}, [1080p]
    text = re.split(r"\b(2160p|1080p|720p|480p|bluray|web-?dl|webrip|remux|hdtv|x26[45]|hevc)\b", text, flags=re.I)[0]
    text = re.sub(r"\s+", " ", text).strip(" -([")
    if text.count("(") > text.count(")"):                           # "Title (" left by a cut year
        text = text[:text.rindex("(")].strip(" -")
    return text, year


def guess_title(path, cfg=None):
    """What a file is, from its folders and name: {"kind": "movie"|"tv", "title", "year", "tmdb_id"}."""
    folder, name = os.path.dirname(path), os.path.splitext(os.path.basename(path))[0]
    top = watch_top(path, cfg) if cfg is not None else ""
    folder_name = os.path.basename(folder)
    in_season_folder = bool(SEASON_FOLDER.match(folder_name))
    if in_season_folder or EPISODE.search(name):
        show_folder = os.path.dirname(folder) if in_season_folder else folder
        if show_folder and show_folder != top and os.path.basename(show_folder):
            source = os.path.basename(show_folder)
        else:                                                       # loose episodes: the show is before "S01E02"
            source = EPISODE.split(name)[0] if EPISODE.search(name) else name
        kind = "tv"
    else:
        source = folder_name if folder and folder != top and folder_name else name
        kind = "movie"
    tag = TMDB_TAG.search(source) or TMDB_TAG.search(name)
    title, year = clean_title(source)
    return {"kind": kind, "title": title, "year": year, "tmdb_id": int(tag.group(1)) if tag else None}


def tmdb_get(api_path, params, key):
    """One TMDB request. A 32-letter key is a v3 "API key"; a long one is a v4 "read access token".
    The key is never logged; errors are turned into plain text without the address."""
    headers = {"Accept": "application/json"}
    if re.fullmatch(r"[0-9a-f]{32}", key):
        params = dict(params, api_key=key)
    else:
        headers["Authorization"] = f"Bearer {key}"
    address = f"{TMDB_API}{api_path}?{urllib.parse.urlencode(params)}"
    try:
        with urllib.request.urlopen(urllib.request.Request(address, headers=headers), timeout=15) as answer:
            return json.loads(answer.read())
    except urllib.error.HTTPError as error:
        raise RuntimeError("TMDB refused the key (check it in Settings → Library)" if error.code in (401, 403)
                           else f"TMDB answered {error.code}") from None
    except (OSError, ValueError):
        raise RuntimeError("TMDB couldn't be reached") from None


def tmdb_lookup(guess, key, folder):
    """{"tmdb_id", "title", "year", "overview", "rating", "poster"} for a guessed title, or {} if TMDB has nothing.
    Answers are saved in tmdb/, so a show's 200 episodes make one request."""
    cache_file = os.path.join(folder, "tmdb", md5(f"{guess['kind']}|{guess['title'].lower()}|{guess['year']}|{guess['tmdb_id']}") + ".json")
    cached = read_json(cache_file)
    if cached and (cached.get("found") or time.time() - cached.get("at", 0) < RETRY_AFTER):
        return cached.get("info") or {}
    kind = guess["kind"]
    if guess["tmdb_id"]:
        result = tmdb_get(f"/{kind}/{guess['tmdb_id']}", {}, key)
    else:
        params = {"query": guess["title"], "include_adult": "false"}
        if guess["year"]:
            params["year" if kind == "movie" else "first_air_date_year"] = guess["year"]
        results = tmdb_get(f"/search/{kind}", params, key).get("results") or []
        if not results and guess["year"]:                           # the year in a name is sometimes off by one
            params.pop("year", None), params.pop("first_air_date_year", None)
            results = tmdb_get(f"/search/{kind}", params, key).get("results") or []
        result = results[0] if results else {}
    info = {}
    if result.get("id"):
        date = result.get("release_date") or result.get("first_air_date") or ""
        info = {"tmdb_id": result["id"], "kind": kind, "title": result.get("title") or result.get("name") or guess["title"],
                "year": int(date[:4]) if date[:4].isdigit() else guess["year"], "overview": result.get("overview", ""),
                "rating": result.get("vote_average"), "poster": result.get("poster_path") or ""}
    write_json(cache_file, {"at": time.time(), "found": bool(info), "info": info})
    return info


def download(address, out_file):
    with urllib.request.urlopen(address, timeout=30) as answer:
        data = answer.read(20_000_000)
    if not (data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n"):
        return False
    with open(out_file, "wb") as handle:
        handle.write(data)
    return True


# ---------------------------------------------------------- 4. a frame ---
def grab_frame(path, out_file):
    """A picture about 10 % into the video, cut to a poster shape, made on the processor at low priority."""
    info = probe(path)
    try:
        duration = float((info.get("format") or {}).get("duration") or 0)
    except ValueError:
        duration = 0
    video = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"
                  and not (s.get("disposition") or {}).get("attached_pic")), {})
    hdr = video.get("color_transfer") in ("smpte2084", "arib-std-b67")
    picture_filter = ((HDR_FILTER if hdr and can_tonemap() else "")
                      + "crop='min(iw,ih*2/3)':ih,scale='min(800,iw)':-2")   # the middle, in a 2:3 poster shape
    seconds = max(0.0, duration * 0.10) if duration else 5
    subprocess.run(["nice", "-n", "15", "ffmpeg", "-v", "error", "-y", "-ss", f"{seconds:.1f}", "-i", path,
                    "-frames:v", "1", "-vf", picture_filter, "-c:v", "png", "-f", "image2", out_file],
                   capture_output=True, timeout=180)
    return os.path.isfile(out_file) and os.path.getsize(out_file) > 0


# ----------------------------------------------------- finding a picture ---
def find_artwork(path, cfg, folder):
    """Look for a picture of this file, in the order at the top. Returns the per-file record (also saved)."""
    options = settings(cfg)
    art_folder = os.path.join(folder, "art")
    os.makedirs(art_folder, exist_ok=True)
    record = {"path": path, "at": time.time(), "source": "", "art": "", "info": {}}

    nearby = artwork_nearby(path, cfg)
    if nearby:
        art = md5("file|" + nearby)
        record.update(source="artwork next to the file", art=art, picture=nearby)
        return record

    art = md5("inside|" + path)
    if cover_inside(path, os.path.join(art_folder, art + ".img")):
        record.update(source="cover art inside the file", art=art)
        return record

    key = (options.get("tmdb_key") or "").strip()
    if key:
        try:
            info = tmdb_lookup(guess_title(path, cfg), key, folder)
            _state["tmdb_error"] = ""
            record["info"] = info
            if info.get("poster"):
                art = md5(f"tmdb|{info['kind']}|{info['tmdb_id']}")
                picture = os.path.join(art_folder, art + ".img")
                if os.path.isfile(picture) or download(TMDB_IMAGES + info["poster"], picture):
                    record.update(source="TMDB", art=art)
                    return record
        except (RuntimeError, OSError) as error:
            _state["tmdb_error"] = str(error)
            record["retry_soon"] = True                              # TMDB down or the key wrong: try again later

    if options.get("use_frames", True):
        art = md5("frame|" + path)
        if grab_frame(path, os.path.join(art_folder, art + ".img")):
            record.update(source="a picture from the video", art=art)
            return record
    record["source"] = "nothing found"
    return record


def record_for(key, cfg, folder):
    """The saved record of one file, made (or remade) when needed. None if the key is unknown."""
    record_file = os.path.join(folder, "files", key + ".json")
    record = read_json(record_file)
    path = _paths.get(key) or (record or {}).get("path")
    if not path or not os.path.isfile(path):
        return None
    if record and record.get("path") == path:
        age = time.time() - record.get("at", 0)
        still_there = record.get("picture") is None or os.path.isfile(record["picture"])
        if record.get("art") and still_there:
            return record
        if not record.get("art") and age < (600 if record.get("retry_soon") else RETRY_AFTER):
            return record
    record = find_artwork(path, cfg, folder)
    write_json(record_file, record)
    return record


def thumbnail(record, width, folder):
    """PNG bytes of a record's picture at this width (made once with ffmpeg, then read from disk)."""
    png_file = os.path.join(folder, "art", f"{record['art']}-{width}.png")
    if os.path.isfile(png_file) and os.path.getsize(png_file) > 0:
        return open(png_file, "rb").read()
    source = record.get("picture") or os.path.join(folder, "art", record["art"] + ".img")
    result = subprocess.run(["nice", "-n", "15", "ffmpeg", "-hide_banner", "-loglevel", "error", "-i", source,
                             "-vf", f"scale='min({width * 2},iw)':-2:flags=lanczos", "-frames:v", "1",   # 2x for sharp screens
                             "-f", "image2pipe", "-c:v", "png", "-compression_level", "9", "pipe:1"],
                            capture_output=True, timeout=60)
    if result.returncode or not result.stdout:
        raise ValueError("Couldn't make the thumbnail.")
    temp_file = png_file + ".tmp"
    with open(temp_file, "wb") as handle:
        handle.write(result.stdout)
    os.replace(temp_file, png_file)
    return result.stdout


# --------------------------------------------------------- hook + routes ---
def file_poster(path, cfg):
    """Hook: Radarr/Sonarr had no poster for this file. Offer ours (made only when the picture is asked for)."""
    options = settings(cfg)
    if not options.get("enabled", True) or not store(cfg) or not path:
        return None
    key = key_for(path)
    _paths[key] = path
    return f"local={key}"


def api_poster(query):
    """GET /api/local-poster?local=KEY&s=small|medium|large → PNG (also reached through /api/poster?local=…)."""
    import macenc_core as core, macenc_library as library
    key = (query.get("local") or [""])[0]
    if not re.fullmatch(r"[0-9a-f]{16}", key):
        raise ValueError("Bad thumbnail address.")
    cfg = core.load_config()
    folder = store(cfg)
    if not folder or not settings(cfg).get("enabled", True):
        raise ValueError("Thumbnails without Radarr/Sonarr are off.")
    width = library.THUMB_WIDTHS.get((query.get("s") or ["medium"])[0], library.THUMB_WIDTHS["medium"])
    with _make_lock:
        record = record_for(key, cfg, folder)
        if not record or not record.get("art"):
            raise ValueError("No picture found for this file.")
        image = thumbnail(record, width, folder)
    return Raw(image, "image/png", [("Cache-Control", "private, max-age=604800")])


def api_info(query):
    """GET /api/local-info?local=KEY → what was found for one file (where the picture came from, TMDB info)."""
    key = (query.get("local") or [""])[0]
    folder = store()
    if not re.fullmatch(r"[0-9a-f]{16}", key) or not folder:
        return {"found": False}
    record = read_json(os.path.join(folder, "files", key + ".json")) or {}
    return {"found": bool(record.get("art")), "source": record.get("source", ""), "info": record.get("info") or {}}


def api_status(query):
    """GET /api/local-posters → for the dashboard question and the Settings card."""
    import macenc_core as core
    cfg = core.load_config()
    options, folder = settings(cfg), store(cfg)
    counts = {}
    if folder:
        for record_file in os.scandir(os.path.join(folder, "files")) if os.path.isdir(os.path.join(folder, "files")) else []:
            source = (read_json(record_file.path) or {}).get("source") or "nothing found"
            counts[source] = counts.get(source, 0) + 1
    return {"enabled": bool(options.get("enabled", True)), "folder": folder or "", "chosen": bool(folder),
            "chosen_but_missing": bool(options.get("folder")) and not folder,
            "default_folder": str(default_folder()), "tmdb_key_set": bool(options.get("tmdb_key")),
            "tmdb_error": _state["tmdb_error"], "counts": counts}


def choose_folder(body):
    """POST /api/local-posters/folder {folder} or {default: true}: make the folder if needed and save it."""
    import macenc_core as core
    folder = str(default_folder()) if body.get("default") else str(body.get("folder") or "").strip().rstrip("/")
    if not folder.startswith("/"):
        raise ValueError("Give the whole folder path, starting with /.")
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError as error:
        raise ValueError(f"Couldn't make that folder: {error.strerror}.")
    if not os.access(folder, os.W_OK | os.X_OK):
        raise ValueError("macenc may not write in that folder. Pick another one, or change its permissions.")
    cfg = core.load_config()
    cfg["local_posters"] = {**settings(cfg), "folder": folder}
    core.save_config(cfg)
    return {"message": f"Thumbnails and movie info will be kept in {folder}.", "folder": folder}


def validate(section, cfg):
    folder = section.get("folder") or ""
    if folder and not os.access(folder, os.W_OK | os.X_OK):
        raise ValueError("Thumbnails without Radarr/Sonarr: macenc may not write in that folder.")
    key = (section.get("tmdb_key") or "").strip()
    if key and not re.fullmatch(r"[A-Za-z0-9._-]{20,400}", key):
        raise ValueError("Thumbnails without Radarr/Sonarr: that doesn't look like a TMDB key (copy the API key or the read access token).")


def requirements(cfg):
    """A line on the Requirements page until a folder is chosen."""
    import macenc_requirements
    options = settings(cfg)
    if not options.get("enabled", True):
        state, found = "off", "switched off (Settings → Library)"
    elif store(cfg):
        state, found = "ok", f"kept in {store(cfg)}" + (" · TMDB key set" if options.get("tmdb_key") else " · no TMDB key (optional)")
    elif options.get("folder"):
        state, found = "warn", f"the chosen folder {options['folder']} is gone: choose it again in Settings → Library"
    else:
        state, found = "warn", "choose where to keep them: the dashboard asks, or Settings → Library"
    return [macenc_requirements._item(
        "Optional, for extra features", "Thumbnails without Radarr/Sonarr",
        "Posters for files Radarr and Sonarr don't know: from artwork next to the file, the file itself, TMDB, or a picture from the video.",
        state, found)]


FEATURE = Feature(
    name="local_posters", title="Thumbnails without Radarr/Sonarr",
    description=("Posters for files that Radarr and Sonarr don't know about, or when you don't use them (Plex isn't needed "
                 "either). macenc uses the first that works: artwork next to the file (poster.jpg, folder.jpg…), cover art "
                 "inside the file, TMDB if you paste a key below, or a picture from the video (made on the processor, never "
                 "the GPU). Nothing is made until you choose where to keep the thumbnails and movie info."),
    settings="local_posters",
    defaults={"enabled": True, "folder": "", "tmdb_key": "", "use_frames": True},
    fields=[
        {"key": "enabled", "type": "bool", "switch": True, "label": "Thumbnails without Radarr/Sonarr",
         "on": "On: files Radarr and Sonarr don't know get a poster too.",
         "off": "Off: only Radarr's and Sonarr's posters are shown."},
        {"key": "folder", "type": "folder", "label": "Keep thumbnails and movie info in",
         "help": "Any folder macenc may write to. About 100 KB per movie or show; a picture from the video is per file."},
        {"key": "tmdb_key", "type": "secret", "label": "TMDB API key (optional)",
         "help": "Free at themoviedb.org → Settings → API. Paste the \"API Key\" or the \"API Read Access Token\". Only the "
                 "title and year guessed from the folder name are sent to TMDB. Leave empty to keep the saved key."},
        {"key": "use_frames", "type": "bool", "label": "If nothing else is found, use a picture from the video"},
    ],
    settings_page="library", validate=validate,
    get={"/api/local-poster": api_poster, "/api/local-info": api_info, "/api/local-posters": api_status},
    post={"/api/local-posters/folder": choose_folder},
    hooks={"file_poster": file_poster, "requirements": requirements},
)
