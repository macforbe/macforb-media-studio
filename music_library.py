"""Music library browser (1.47.0): the music folders as artists → albums → songs, with artwork, for the
Music tab (features/music.py routes /api/music/library and /api/music/art).

Layout: the folders under a music folder are artists, the folders under an artist are albums, and any
deeper folders (CD 01, CD 02…) belong to their album. That is how Lidarr, Plex and most taggers lay a
library out. A song straight in the music folder is under "(Loose songs)", one straight in an artist's
folder under "(No album)".

Artwork, first found wins, saved once as a small JPEG in <data>/music-art/ (so a page of 100 albums
doesn't read 100 big pictures):
  album   a picture in the album's folder (cover.jpg, folder.jpg, front.jpg… or the only picture there)
          → Lidarr's cover for that album (matched by the folder its songs are in)
          → the cover inside the first song (most FLAC and MP3 files carry one)
          → online: MusicBrainz + Cover Art Archive (Settings → Encoding → Music → Look up covers online)
  artist  Lidarr's artist picture → a picture in the artist's folder → the first album's cover
A cover that can't be found is remembered for a week, so it isn't searched for on every page view.
Only names of artists and albums are sent online (to musicbrainz.org and coverartarchive.org), and only
when that setting is on.
"""
import hashlib, json, os, re, subprocess, threading, time, urllib.parse, urllib.request

import macenc_core as core

ART_DIR = core.DATA / "music-art"
ART_SIZE = 360                       # thumbnail width in pixels (tiles are about 180 px, sharp on HiDPI)
MISS_SECONDS = 7 * 86400             # a cover that wasn't found is looked for again after a week
INDEX_SECONDS = 120                  # the folder walk is re-done at most every 2 minutes
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp")
ALBUM_ART_NAMES = ("cover", "folder", "front", "album", "albumart", "albumartlarge", "thumb")
ARTIST_ART_NAMES = ("artist", "folder", "poster", "thumb")
LOOSE, NO_ALBUM = "(Loose songs)", "(No album)"
USER_AGENT = f"macenc/{core.VERSION} (self-hosted media re-encoder)"

_index = {"at": 0.0, "artists": None}
_index_lock = threading.Lock()
_art_locks, _art_locks_guard = {}, threading.Lock()
_online_lock = threading.Lock()      # MusicBrainz asks for one request a second at most
_online_last = [0.0]
_lidarr = {"at": 0.0, "artists": None, "albums": {}}


# ------------------------------------------------------------------ index ---
def build_index(cfg=None):
    """{artist name: {"name", "dir", "albums": {album name: {"name", "dir", "songs": [...]}}}}."""
    cfg = cfg or core.load_config()
    done, skipped = core.read_done(), core.read_skipped()
    queued = {item["file"] for item in core.queue_items()}
    claimed = core.claimed_paths()
    artists = {}
    for root in core.watch_folders(cfg, ("music",)):
        for path in core.video_files([root], music=True):
            if not core.MUSIC_EXT.search(path):
                continue
            try:
                size = os.stat(path).st_size
            except OSError:
                continue
            parts = os.path.relpath(path, root).split(os.sep)
            if len(parts) == 1:
                artist_name, artist_dir, album_name, album_dir = LOOSE, root, LOOSE, root
            elif len(parts) == 2:
                artist_name, artist_dir = parts[0], os.path.join(root, parts[0])
                album_name, album_dir = NO_ALBUM, artist_dir
            else:
                artist_name, artist_dir = parts[0], os.path.join(root, parts[0])
                album_name, album_dir = parts[1], os.path.join(artist_dir, parts[1])
            # kept: looked at and left alone (skipped.tsv says why); waiting: not queued yet (the music
            # scan queues what is worth it; an Opus file never is)
            state = ("encoding" if path in claimed else "encoded" if path in done
                     else "queued" if path in queued else "kept" if path in skipped or path.lower().endswith(".opus")
                     else "waiting")
            artist = artists.setdefault(artist_name, {"name": artist_name, "dir": artist_dir, "albums": {}})
            album = artist["albums"].setdefault(album_name, {"name": album_name, "dir": album_dir, "songs": []})
            album["songs"].append({"name": os.path.basename(path), "file": path, "size": size, "state": state,
                                   "why": skipped.get(path, ""),
                                   "disc": parts[2] if len(parts) > 3 else "",
                                   "ext": os.path.splitext(path)[1][1:].lower()})
    return artists


def index(fresh=False):
    with _index_lock:
        if fresh or _index["artists"] is None or time.time() - _index["at"] > INDEX_SECONDS:
            _index["artists"], _index["at"] = build_index(), time.time()
        return _index["artists"]


def _counts(songs):
    states = {}
    for song in songs:
        states[song["state"]] = states.get(song["state"], 0) + 1
    return {"songs": len(songs), "bytes": sum(song["size"] for song in songs),
            "encoded": states.get("encoded", 0), "queued": states.get("queued", 0) + states.get("encoding", 0)}


YEAR = re.compile(r"[(\[](\d{4})[)\]]")


def artists_list(search=""):
    search = search.strip().lower()
    result = []
    for artist in index().values():
        songs = [song for album in artist["albums"].values() for song in album["songs"]]
        if search and search not in artist["name"].lower() and not any(search in a.lower() for a in artist["albums"]):
            continue
        result.append(dict(_counts(songs), name=artist["name"], albums=len(artist["albums"])))
    return sorted(result, key=lambda a: (a["name"] == LOOSE, a["name"].lower().removeprefix("the ")))


def albums_list(artist_name):
    artist = index().get(artist_name)
    if not artist:
        raise ValueError("That artist isn't in the music folders any more.")
    albums = []
    for album in artist["albums"].values():
        year = YEAR.search(album["name"])
        albums.append(dict(_counts(album["songs"]), name=album["name"], year=int(year.group(1)) if year else None))
    return sorted(albums, key=lambda a: (a["year"] or 9999, a["name"].lower()))


def songs_list(artist_name, album_name):
    album = (index().get(artist_name) or {}).get("albums", {}).get(album_name)
    if not album:
        raise ValueError("That album isn't in the music folders any more.")
    return sorted(album["songs"], key=lambda s: (s["disc"], s["name"].lower()))


# ---------------------------------------------------------------- artwork ---
def _lock_for(key):
    with _art_locks_guard:
        return _art_locks.setdefault(key, threading.Lock())


def _thumbnail(source, target, from_song=False):
    """Make a small JPEG from a picture (or from the cover inside a song). True when it worked."""
    temporary = target.with_suffix(".tmp.jpg")
    command = ["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-y", "-i", str(source)]
    if from_song:
        command += ["-an", "-map", "0:v:0"]
    command += ["-vf", f"scale='min({ART_SIZE},iw)':-2", "-frames:v", "1", "-q:v", "4", str(temporary)]
    try:
        ok = subprocess.run(command, capture_output=True, timeout=30, stdin=subprocess.DEVNULL).returncode == 0
    except (OSError, subprocess.SubprocessError):
        ok = False
    if ok and temporary.exists() and temporary.stat().st_size > 0:
        os.replace(temporary, target)
        return True
    temporary.unlink(missing_ok=True)
    return False


def _download(url, headers=None, limit=15_000_000):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    with urllib.request.urlopen(request, timeout=20) as response:
        return response.read(limit)


def _picture_in(folder, names, recurse=True):
    """A picture in folder whose name starts with one of names, or the only picture there (CD folders too)."""
    try:
        files = sorted(os.listdir(folder))
    except OSError:
        return None
    pictures = [f for f in files if f.lower().endswith(IMAGE_EXT) and not f.startswith(".")]
    for name in names:
        for picture in pictures:
            if os.path.splitext(picture)[0].lower().replace(" ", "").replace("_", "").startswith(name):
                return os.path.join(folder, picture)
    if len(pictures) == 1:
        return os.path.join(folder, pictures[0])
    if recurse:
        for sub in files:
            if os.path.isdir(os.path.join(folder, sub)):
                found = _picture_in(os.path.join(folder, sub), names, recurse=False)
                if found:
                    return found
    return None


def _lidarr_section(cfg):
    section = cfg.get("music") or {}
    return section if section.get("lidarr_url") and section.get("api_key") else None


def _lidarr_get(section, url_path):
    base = section["lidarr_url"].rstrip("/")
    return _download(base + url_path, {"X-Api-Key": section["api_key"]})


def _lidarr_artist(cfg, artist_dir):
    """Lidarr's artist whose folder is artist_dir, or None. The artist list is kept for 10 minutes."""
    section = _lidarr_section(cfg)
    if not section:
        return None, None
    if _lidarr["artists"] is None or time.time() - _lidarr["at"] > 600:
        try:
            _lidarr["artists"] = json.loads(_lidarr_get(section, "/api/v1/artist"))
        except Exception:
            _lidarr["artists"] = []
        _lidarr["at"], _lidarr["albums"] = time.time(), {}
    wanted = os.path.normpath(artist_dir)
    for artist in _lidarr["artists"]:
        if os.path.normpath(artist.get("path") or "") == wanted:
            return section, artist
    return section, None


def _is_picture(data):
    return bool(data) and (data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n" or data[8:12] == b"WEBP")


def _lidarr_image(section, kind, item_id, images, cover_type):
    """Lidarr's picture for an artist or album (kind "artist"/"album"): its own copy through the API
    (/api/v1/mediacover/…, the 500 px one first), then the picture's address online. The /MediaCover/…
    address in the list only gives Lidarr's web page back."""
    if not any(image.get("coverType") == cover_type for image in images or []):
        return None
    for size in ("-500", ""):
        try:
            data = _lidarr_get(section, f"/api/v1/mediacover/{kind}/{item_id}/{cover_type}{size}.jpg")
            if _is_picture(data):
                return data
        except Exception:
            pass
    for image in images or []:
        remote = image.get("remoteUrl") or ""
        if image.get("coverType") == cover_type and remote.startswith("http"):
            try:
                data = _download(remote)
                if _is_picture(data):
                    return data
            except Exception:
                pass
    return None


def _lidarr_album_cover(cfg, artist_dir, album_dir):
    section, artist = _lidarr_artist(cfg, artist_dir)
    if not artist:
        return None
    albums = _lidarr["albums"].get(artist["id"])
    if albums is None:
        try:
            album_list = json.loads(_lidarr_get(section, f"/api/v1/album?artistId={artist['id']}"))
            track_files = json.loads(_lidarr_get(section, f"/api/v1/trackfile?artistId={artist['id']}"))
        except Exception:
            album_list, track_files = [], []
        by_id = {album["id"]: album for album in album_list}
        albums = {}
        for track_file in track_files:
            # the album folder of each of Lidarr's songs (a CD 01 folder counts as its album's)
            relative = os.path.relpath(os.path.dirname(track_file.get("path") or ""), artist_dir).split(os.sep)
            if relative and relative[0] not in ("", ".", "..") and track_file.get("albumId") in by_id:
                albums.setdefault(os.path.join(artist_dir, relative[0]), by_id[track_file["albumId"]])
        _lidarr["albums"][artist["id"]] = albums
    album = albums.get(os.path.normpath(album_dir))
    return _lidarr_image(section, "album", album["id"], album.get("images"), "cover") if album else None


def _online_cover(artist_name, album_name):
    """Cover Art Archive front cover of the MusicBrainz release group that matches. Bytes or None."""
    title = YEAR.sub("", album_name).strip(" -_")
    if not title or album_name in (LOOSE, NO_ALBUM) or artist_name == LOOSE:
        return None
    query = f'releasegroup:"{title}" AND artist:"{artist_name}"'
    with _online_lock:
        wait = 1.1 - (time.time() - _online_last[0])
        if wait > 0:
            time.sleep(wait)
        _online_last[0] = time.time()
        try:
            answer = json.loads(_download("https://musicbrainz.org/ws/2/release-group/?fmt=json&limit=3&query="
                                          + urllib.parse.quote(query)))
        except Exception:
            return None
    for group in answer.get("release-groups") or []:
        if int(group.get("score") or 0) < 90:
            continue
        try:
            return _download(f"https://coverartarchive.org/release-group/{group['id']}/front-500")
        except Exception:
            continue
    return None


def art_file(artist_name, album_name=None):
    """The thumbnail for an artist (album_name None) or an album: a file path, or None if there is none."""
    artist = index().get(artist_name)
    if not artist:
        return None
    album = artist["albums"].get(album_name) if album_name else None
    if album_name and not album:
        return None
    key = hashlib.sha1(f"{artist['dir']}\0{album['dir'] if album else ''}\0{album_name or ''}".encode()).hexdigest()
    ART_DIR.mkdir(parents=True, exist_ok=True)
    target, miss = ART_DIR / f"{key}.jpg", ART_DIR / f"{key}.none"
    if target.exists():
        return target
    if miss.exists() and time.time() - miss.stat().st_mtime < MISS_SECONDS:
        return None
    with _lock_for(key):
        if target.exists():
            return target
        cfg = core.load_config()
        made = False
        if album:
            made = _album_art(cfg, artist, album, target)
        else:
            made = _artist_art(cfg, artist, target)
        if made:
            miss.unlink(missing_ok=True)
            return target
        miss.touch()
        return None


def _from_bytes(data, target):
    if not data:
        return False
    source = target.with_suffix(".download")
    source.write_bytes(data)
    try:
        return _thumbnail(source, target)
    finally:
        source.unlink(missing_ok=True)


def _album_art(cfg, artist, album, target):
    if album["name"] not in (LOOSE, NO_ALBUM):
        picture = _picture_in(album["dir"], ALBUM_ART_NAMES)
        if picture and _thumbnail(picture, target):
            return True
        if _from_bytes(_lidarr_album_cover(cfg, artist["dir"], album["dir"]), target):
            return True
    for song in sorted(album["songs"], key=lambda s: (s["disc"], s["name"]))[:2]:
        if _thumbnail(song["file"], target, from_song=True):
            return True
    if (cfg.get("music") or {}).get("art_online", True):
        return _from_bytes(_online_cover(artist["name"], album["name"]), target)
    return False


def _artist_art(cfg, artist, target):
    if artist["name"] != LOOSE:
        section, lidarr_artist = _lidarr_artist(cfg, artist["dir"])
        if lidarr_artist and _from_bytes(_lidarr_image(section, "artist", lidarr_artist["id"],
                                                        lidarr_artist.get("images"), "poster"), target):
            return True
        picture = _picture_in(artist["dir"], ARTIST_ART_NAMES, recurse=False)
        if picture and _thumbnail(picture, target):
            return True
    for album_name in [a["name"] for a in albums_list(artist["name"])][:3]:
        cover = art_file(artist["name"], album_name)
        if cover:
            target.write_bytes(cover.read_bytes())
            return True
    return False
