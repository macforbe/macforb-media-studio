#!/usr/bin/env python3
"""Movie and TV libraries for the dashboard's Movies and TV Shows pages, read from Radarr and Sonarr.

  movies()          list of movies with details, file info and macenc status
  poster(id, size)  PNG thumbnail (made once with ffmpeg, cached in cache/posters/)
  delete(id, ...)   delete a movie and its files through Radarr, then tidy macenc and ask Plex to rescan
  shows(), delete_show(), queue_show()   the same for Sonarr series
"""
import json
import os
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import macenc_core as core

THUMB_WIDTHS = {"small": 120, "medium": 180, "large": 260}
POSTERS = core.CACHE / "posters"
_cache = {"at": 0, "items": None, "error": None}
_tv_cache = {"at": 0, "items": None}
APP_NAME = {"radarr": "Radarr", "sonarr": "Sonarr"}
_lock = threading.Lock()


class LibraryError(ValueError):
    pass


def _arr(cfg, app="radarr"):
    settings = cfg["arr"][app]
    import arr_notify
    key = arr_notify.api_key(cfg, app)
    if not settings.get("url") or not key:
        what = "movies" if app == "radarr" else "TV shows"
        raise LibraryError(f"Add {APP_NAME[app]}'s address and API key in Settings → Integrations to see your {what}.")
    return settings["url"].rstrip("/"), key


def _request(cfg, method, path, raw=False, timeout=30, app="radarr"):
    name = APP_NAME[app]
    url, key = _arr(cfg, app)
    request = urllib.request.Request(url + path, method=method, headers={"X-Api-Key": key})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = response.read()
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise LibraryError(f"{name} refused the API key.")
        if e.code == 404:
            raise LibraryError(f"{name} doesn't know that item (already deleted?).")
        raise LibraryError(f"{name} answered {e.code}.")
    except (urllib.error.URLError, OSError) as e:
        raise LibraryError(f"Can't reach {name} at {url}: {getattr(e, 'reason', e)}")
    return data if raw else json.loads(data or b"null")


def _status(host_file, done, skipped, candidates, queued, claimed):
    if not host_file:
        return "missing", ""
    if host_file in claimed:
        return "encoding", ""
    if host_file in done:
        old, new = done[host_file]
        return "encoded", f"{old - new}"
    if host_file in queued:
        return "queued", ""
    if host_file in skipped:
        return "skipped", skipped[host_file]
    if host_file in candidates:
        return "waiting", ""
    return "fine", ""


def movies(cfg=None, max_age=60):
    """All Radarr movies with what the page shows. Cached for MAX_AGE seconds."""
    cfg = cfg or core.load_config()
    with _lock:
        if _cache["items"] is not None and time.time() - _cache["at"] < max_age:
            return _cache["items"]
        radarr_movies = _request(cfg, "GET", "/api/v3/movie")
        maps = core.pathmap()
        done, skipped = core.read_done(), core.read_skipped()
        candidates = {item["path"] for item in core.read_candidates()}
        queued = {entry["file"] for entry in core.queue_items()}
        claimed = core.claimed_paths()
        result = []
        for movie in radarr_movies:
            movie_file = movie.get("movieFile") or {}
            media_info = movie_file.get("mediaInfo") or {}
            host_file = core.to_host(movie_file["path"], maps) if movie_file.get("path") else ""
            status, detail = _status(host_file, done, skipped, candidates, queued, claimed)
            rating_list = movie.get("ratings") or {}
            poster = next((i.get("url", "") for i in movie.get("images", []) if i.get("coverType") == "poster"), "")
            hdr = media_info.get("videoDynamicRangeType") or media_info.get("videoDynamicRange") or ""
            resolution = media_info.get("resolution", "")
            try:
                width = int(resolution.split("x")[0])
                res_label = "4K" if width >= 3000 else "1080p" if width >= 1700 else "720p" if width >= 1100 else "SD"
            except ValueError:
                res_label = ""
            subs = [stream.get("language", "") for stream in media_info.get("subtitleStreams", []) or []]
            result.append({
                "id": movie["id"], "title": movie.get("title", ""), "year": movie.get("year") or "",
                "sort": movie.get("sortTitle") or movie.get("title", "").lower(),
                "overview": movie.get("overview", ""), "runtime": movie.get("runtime") or 0,
                "genres": movie.get("genres", [])[:3], "cert": movie.get("certification", ""),
                "studio": movie.get("studio", ""), "collection": (movie.get("collection") or {}).get("title", ""),
                "imdb": movie.get("imdbId", ""), "tmdb": movie.get("tmdbId"), "trailer": movie.get("youTubeTrailerId", ""),
                "ratings": {k: round(float(v.get("value", 0)), 1) for k, v in rating_list.items()
                            if isinstance(v, dict) and v.get("value")},
                "added": movie.get("added", ""), "monitored": bool(movie.get("monitored")),
                "has_poster": bool(poster),
                "file": host_file, "size": movie_file.get("size") or movie.get("sizeOnDisk") or 0,
                "quality": ((movie_file.get("quality") or {}).get("quality") or {}).get("name", ""),
                "res": res_label, "codec": (media_info.get("videoCodec") or "").upper().replace("H265", "HEVC").replace("X265", "HEVC"),
                "hdr": hdr, "audio": f"{media_info.get('audioCodec', '')} {media_info.get('audioChannels', '')}".strip(),
                "audio_tracks": media_info.get("audioStreamCount") or 0, "subs": len(subs),
                "status": status, "detail": detail,
            })
        _cache.update(at=time.time(), items=result)
        return result


def invalidate():
    _cache["at"] = 0


def poster(movie_id, size="medium", cfg=None, app="radarr"):
    """PNG thumbnail bytes for a movie or series (made from Radarr's/Sonarr's poster, cached on disk)."""
    cfg = cfg or core.load_config()
    width = THUMB_WIDTHS.get(size, THUMB_WIDTHS["medium"])
    movie_id = int(movie_id)
    png_file = POSTERS / f"{'tv-' if app == 'sonarr' else ''}{movie_id}-{width}.png"
    if png_file.exists() and png_file.stat().st_size > 0:
        return png_file.read_bytes()
    image = None
    for name in ("poster-500.jpg", "poster.jpg"):     # Radarr keeps a 500px copy; fall back to full size
        try:
            image = _request(cfg, "GET", f"/api/v3/mediacover/{movie_id}/{name}", raw=True, timeout=20, app=app)
            if image[:3] == b"\xff\xd8\xff" or image[:8] == b"\x89PNG\r\n\x1a\n":
                break
            image = None
        except LibraryError:
            continue
    if not image:
        raise LibraryError("No poster.")
    POSTERS.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "image2pipe", "-i", "pipe:0",
                        "-vf", f"scale={width * 2}:-2:flags=lanczos", "-frames:v", "1",   # 2x for sharp screens
                        "-f", "image2pipe", "-c:v", "png", "-compression_level", "9", "pipe:1"],
                       input=image, capture_output=True, timeout=30)
    if result.returncode or not result.stdout:
        raise LibraryError("Couldn't make the thumbnail.")
    temp_file = png_file.with_suffix(".tmp")
    temp_file.write_bytes(result.stdout)
    temp_file.replace(png_file)
    return result.stdout


def backdrop(item_id, app="radarr", cfg=None):
    """JPEG bytes of a movie's or series' wide fan art (1280 px), for the dashboard's "Encoding now" banner (1.27.0).
    Cached on disk next to the posters."""
    cfg = cfg or core.load_config()
    item_id = int(item_id)
    jpg_file = POSTERS / f"{'tv-' if app == 'sonarr' else ''}{item_id}-fanart.jpg"
    if jpg_file.exists() and jpg_file.stat().st_size > 0:
        return jpg_file.read_bytes()
    image = None
    for name in ("fanart.jpg", "fanart-360.jpg"):
        try:
            image = _request(cfg, "GET", f"/api/v3/mediacover/{item_id}/{name}", raw=True, timeout=20, app=app)
            if image[:3] == b"\xff\xd8\xff" or image[:8] == b"\x89PNG\r\n\x1a\n":
                break
            image = None
        except LibraryError:
            continue
    if not image:
        raise LibraryError("No fan art.")
    POSTERS.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "image2pipe", "-i", "pipe:0",
                             "-vf", "scale='min(1280,iw)':-2:flags=lanczos", "-frames:v", "1", "-q:v", "4",
                             "-f", "image2pipe", "-c:v", "mjpeg", "pipe:1"], input=image, capture_output=True, timeout=30)
    if result.returncode or not result.stdout:
        raise LibraryError("Couldn't make the fan art.")
    temp_file = jpg_file.with_suffix(".tmp")
    temp_file.write_bytes(result.stdout)
    temp_file.replace(jpg_file)
    return result.stdout


def clear_posters():
    shutil.rmtree(POSTERS, ignore_errors=True)


def delete(movie_id, exclude=True, cfg=None):
    """Delete a movie's files through Radarr, then remove it from macenc's queue and ask Plex to rescan."""
    cfg = cfg or core.load_config()
    movie_id = int(movie_id)
    movie = _request(cfg, "GET", f"/api/v3/movie/{movie_id}")
    title = f"{movie.get('title', '?')} ({movie.get('year', '')})"
    folder = core.to_host(movie.get("path", ""))
    if not folder or not core.in_watch_folders(folder + "/x"):
        raise LibraryError(f"{title} isn't inside your watch folders, so macenc won't delete it.")
    if folder.rstrip("/") in core.watch_folders():
        # deleting "the movie's folder" would then delete a whole watch folder: never do that
        raise LibraryError(f"Radarr/Sonarr says {title} lives directly in a watch folder, so deleting it "
                           "would delete the whole folder. Fix its path in Radarr/Sonarr first.")
    if any(claimed == folder or claimed.startswith(folder + "/") for claimed in core.claimed_paths()):
        raise LibraryError(f"{title} is being encoded right now. Stop that GPU first.")
    query = urllib.parse.urlencode({"deleteFiles": "true", "addImportExclusion": "true" if exclude else "false"})
    _request(cfg, "DELETE", f"/api/v3/movie/{movie_id}?{query}")
    # tidy macenc: queue entries and the scan cache for that folder
    like = folder.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "/%"
    with core.db() as con:
        removed_from_queue = con.execute("DELETE FROM queue WHERE path LIKE ? ESCAPE '\\'", (like,)).rowcount
        con.execute("DELETE FROM files WHERE path LIKE ? ESCAPE '\\'", (like,))
    for poster_file in POSTERS.glob(f"{movie_id}-*.png"):
        poster_file.unlink(missing_ok=True)
    notes = [f"Deleted {title} through Radarr" + (" and blocked it from being added again." if exclude else ".")]
    if removed_from_queue:
        notes.append("Removed it from the encode queue.")
    try:
        message = core.plex_refresh(folder, cfg)       # rescans the parent folder so Plex drops it
        if message:
            notes.append("Plex asked to rescan." if "requested" in message else message)
    except Exception as e:
        notes.append(f"Plex rescan failed: {e}")
    invalidate()
    with open(core.LOG, "a") as log_file:
        log_file.write(time.strftime("%Y-%m-%d %H:%M:%S") + f" [web] DELETED {folder} (through Radarr)\n")
    return " ".join(notes)


def plex_rescan(movie_id, cfg=None):
    cfg = cfg or core.load_config()
    movie = next((x for x in movies(cfg) if x["id"] == int(movie_id)), None)
    if not movie or not movie["file"]:
        raise LibraryError("That movie has no file.")
    return core.plex_refresh(movie["file"], cfg) or "Plex isn't set up (Settings → Integrations)."


# ------------------------------------------------------------------ TV ---
def _under(paths, folder):
    prefix = folder.rstrip("/") + "/"
    return [path for path in paths if path.startswith(prefix)]


def shows(cfg=None, max_age=60):
    """All Sonarr series with seasons and macenc progress for their episode files."""
    cfg = cfg or core.load_config()
    with _lock:
        if _tv_cache["items"] is not None and time.time() - _tv_cache["at"] < max_age:
            return _tv_cache["items"]
        sonarr_series = _request(cfg, "GET", "/api/v3/series", app="sonarr")
        maps = core.pathmap()
        done, skipped = core.read_done(), core.read_skipped()
        cands = core.read_candidates()
        queued = [queued_files["file"] for queued_files in core.queue_items()]
        claimed = list(core.claimed_paths())
        result = []
        for series in sonarr_series:
            folder = core.to_host(series.get("path", ""), maps)
            if not folder:
                continue      # a series with no folder: nothing on disk to show
            stats = series.get("statistics") or {}
            encoded_files = _under(done, folder)
            saved = sum(done[path][0] - done[path][1] for path in encoded_files)
            encoding_files = _under(claimed, folder)
            queued_files = _under(queued, folder)
            skipped_files = _under(skipped, folder)
            waiting = [item["path"] for item in cands if item["path"].startswith(folder.rstrip("/") + "/")
                       and item["path"] not in done and item["path"] not in skipped]
            files = stats.get("episodeFileCount", 0)
            status = ("missing" if not files else "encoding" if encoding_files else "queued" if queued_files else
                      "waiting" if waiting else "encoded" if encoded_files else "fine")
            seasons = [{"n": season["seasonNumber"], "files": (season.get("statistics") or {}).get("episodeFileCount", 0),
                        "eps": (season.get("statistics") or {}).get("episodeCount", 0),
                        "size": (season.get("statistics") or {}).get("sizeOnDisk", 0), "monitored": bool(season.get("monitored"))}
                       for season in series.get("seasons", []) if season.get("seasonNumber", 0) > 0 or
                       (season.get("statistics") or {}).get("episodeFileCount")]
            rating = series.get("ratings") or {}
            result.append({
                "id": series["id"], "title": series.get("title", ""), "year": series.get("year") or "",
                "sort": series.get("sortTitle") or series.get("title", "").lower(),
                "overview": series.get("overview", ""), "runtime": series.get("runtime") or 0,
                "genres": series.get("genres", [])[:3], "cert": series.get("certification", ""),
                "network": series.get("network", ""), "show_status": series.get("status", ""),
                "first": (series.get("firstAired") or "")[:4], "last": (series.get("lastAired") or "")[:4],
                "imdb": series.get("imdbId", ""), "tvdb": series.get("tvdbId"), "slug": series.get("titleSlug", ""),
                "rating": round(float(rating.get("value") or 0), 1), "votes": rating.get("votes") or 0,
                "added": series.get("added", ""), "monitored": bool(series.get("monitored")),
                "has_poster": any(i.get("coverType") == "poster" for i in series.get("images", [])),
                "folder": folder, "size": stats.get("sizeOnDisk", 0),
                "files": files, "episodes": stats.get("episodeCount", 0), "seasons": seasons,
                "enc": {"encoded": len(encoded_files), "saved": saved, "waiting": len(waiting), "queued": len(queued_files),
                        "encoding": len(encoding_files), "skipped": len(skipped_files)},
                "status": status,
            })
        _tv_cache.update(at=time.time(), items=result)
        return result


def invalidate_tv():
    _tv_cache["at"] = 0


def queue_show(series_id, cfg=None):
    """Put every episode of a series that is waiting to encode into the queue."""
    cfg = cfg or core.load_config()
    series = next((x for x in shows(cfg) if x["id"] == int(series_id)), None)
    if not series:
        raise LibraryError("Sonarr doesn't know that show.")
    if not core.in_watch_folders(series["folder"] + "/x", cfg):
        raise LibraryError(f"{series['title']} isn't inside your TV watch folders.")
    done, skipped = core.read_done(), core.read_skipped()
    prefix = series["folder"].rstrip("/") + "/"
    paths = sorted(item["path"] for item in core.read_candidates()
                   if item["path"].startswith(prefix) and item["path"] not in done and item["path"] not in skipped
                   and os.path.isfile(item["path"]))
    added = 0
    with core.db() as con:
        for path in paths:
            added += core.add_to_queue(con, path, "you")
    invalidate_tv()
    if not paths:
        return f"Nothing of {series['title']} is waiting to encode."
    return f"Queued {added} episode(s) of {series['title']}." + (f" {len(paths) - added} were already queued." if added < len(paths) else "")


def delete_show(series_id, exclude=True, cfg=None):
    """Delete a series and all its files through Sonarr, then tidy macenc and ask Plex to rescan."""
    cfg = cfg or core.load_config()
    series_id = int(series_id)
    series = _request(cfg, "GET", f"/api/v3/series/{series_id}", app="sonarr")
    title = f"{series.get('title', '?')} ({series.get('year', '')})"
    folder = core.to_host(series.get("path", ""))
    if not folder or not core.in_watch_folders(folder + "/x"):
        raise LibraryError(f"{title} isn't inside your watch folders, so macenc won't delete it.")
    if folder.rstrip("/") in core.watch_folders():
        # deleting "the movie's folder" would then delete a whole watch folder: never do that
        raise LibraryError(f"Radarr/Sonarr says {title} lives directly in a watch folder, so deleting it "
                           "would delete the whole folder. Fix its path in Radarr/Sonarr first.")
    if any(claimed == folder or claimed.startswith(folder + "/") for claimed in core.claimed_paths()):
        raise LibraryError(f"An episode of {title} is being encoded right now. Stop that GPU first.")
    query = urllib.parse.urlencode({"deleteFiles": "true", "addImportListExclusion": "true" if exclude else "false"})
    _request(cfg, "DELETE", f"/api/v3/series/{series_id}?{query}", app="sonarr")
    like = folder.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "/%"
    with core.db() as con:
        removed_from_queue = con.execute("DELETE FROM queue WHERE path LIKE ? ESCAPE '\\'", (like,)).rowcount
        con.execute("DELETE FROM files WHERE path LIKE ? ESCAPE '\\'", (like,))
    for poster_file in POSTERS.glob(f"tv-{series_id}-*.png"):
        poster_file.unlink(missing_ok=True)
    notes = [f"Deleted {title} through Sonarr" + (" and blocked it from being added again." if exclude else ".")]
    if removed_from_queue:
        notes.append(f"Removed {removed_from_queue} episode(s) from the encode queue.")
    try:
        message = core.plex_refresh(folder, cfg)
        if message:
            notes.append("Plex asked to rescan." if "requested" in message else message)
    except Exception as e:
        notes.append(f"Plex rescan failed: {e}")
    invalidate_tv()
    with open(core.LOG, "a") as log_file:
        log_file.write(time.strftime("%Y-%m-%d %H:%M:%S") + f" [web] DELETED {folder} (through Sonarr)\n")
    return " ".join(notes)


def plex_rescan_show(series_id, cfg=None):
    cfg = cfg or core.load_config()
    series = next((x for x in shows(cfg) if x["id"] == int(series_id)), None)
    if not series or not series["files"]:
        raise LibraryError("That show has no files.")
    return core.plex_refresh(series["folder"] + "/x", cfg) or "Plex isn't set up (Settings → Integrations)."
