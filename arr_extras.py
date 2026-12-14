#!/usr/bin/env python3
"""Extra Radarr / Sonarr / Bazarr helpers (since 1.20.0).

  is_animation(path)          is this an animated film/show? (stronger compression: Settings → Encoding)
  season_still_arriving(path) is Sonarr still downloading or importing more of this episode's season?
  tag_encoded(paths)          add the "macenc-encoded" tag to the movies/shows these files belong to
  x265_status()               how the Radarr/Sonarr quality profiles score x265 releases (read only)
  tell_bazarr(path)           ask Bazarr to look at the new file's subtitles again

Nothing here deletes anything in Radarr/Sonarr. The only changes are adding a tag (and creating
the tag itself the first time).

Command line:
  arr_extras.py tag-all [--dry-run]   tag every movie/show macenc has already encoded
  arr_extras.py x265                  print the x265 scores of every quality profile
"""
import json, os, re, sys, time, urllib.parse, urllib.request

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import macenc_core as core  # noqa: E402
import arr_notify  # noqa: E402

CACHE = core.APP / "cache"
LIBRARY_CACHE_SECONDS = 3600      # genres and folders hardly change: ask Radarr/Sonarr once an hour
QUEUE_CACHE_SECONDS = 60          # Sonarr's download queue changes quickly
ANIMATION_FOLDERS = {"anime", "animation", "animated", "cartoons"}


def connection(cfg, app):
    """(url, api key) of Radarr or Sonarr, or (None, None) if it isn't set up."""
    url, key = cfg["arr"][app]["url"], arr_notify.api_key(cfg, app)
    return (url, key) if url and key else (None, None)


def cached(name, max_age, fetch):
    """fetch() once per max_age seconds; the result is kept in cache/<name>.json."""
    cache_file = CACHE / f"{name}.json"
    try:
        if time.time() - cache_file.stat().st_mtime < max_age:
            return json.loads(cache_file.read_text())
    except (OSError, ValueError):
        pass
    data = fetch()
    CACHE.mkdir(exist_ok=True)
    temporary = cache_file.with_suffix(".tmp")
    temporary.write_text(json.dumps(data))
    temporary.replace(cache_file)
    return data


def library(app):
    """Every movie (Radarr) or show (Sonarr): [{id, title, folder, animated}], folder as the container sees it."""
    def fetch():
        cfg = core.load_config()
        url, key = connection(cfg, app)
        if not url:
            return []
        items = []
        for item in arr_notify.call(url, key, "movie" if app == "radarr" else "series"):
            genres = {genre.lower() for genre in item.get("genres") or []}
            items.append({"id": item["id"], "title": item.get("title", ""),
                          "folder": (item.get("path") or "").rstrip("/") + "/",
                          "animated": "animation" in genres or "anime" in genres or item.get("seriesType") == "anime"})
        return items
    try:
        return cached(f"{app}-library", LIBRARY_CACHE_SECONDS, fetch)
    except Exception:
        return []                       # Radarr/Sonarr not reachable right now


def find_item(path):
    """(app, item) the file belongs to, or (None, None)."""
    container_path = arr_notify.to_container(path)
    for app in ("radarr", "sonarr"):
        for item in library(app):
            if container_path.startswith(item["folder"]):
                return app, item
    return None, None


# ------------------------------------------------------------ animation ---
def is_animation(path):
    """True for animated films and shows: a folder called Anime/Animation in the path (the Plex
    libraries here are split that way), or Radarr/Sonarr list the genre Animation / type anime."""
    if any(part.lower() in ANIMATION_FOLDERS for part in path.split("/")[:-1]):
        return True
    app, item = find_item(path)
    return bool(item and item["animated"])


# ---------------------------------------------------------- season wait ---
EPISODE_NUMBER = re.compile(r"\bS(\d{1,3})E\d{1,4}", re.I)


def season_still_arriving(path):
    """True while Sonarr still has downloads or imports of the same show and season in its queue
    (a season pack arriving episode by episode). Then macenc waits and encodes the season
    together once it's all there, instead of starting while files are still being moved in."""
    season = EPISODE_NUMBER.search(os.path.basename(path))
    if not season:
        return False
    app, show = find_item(path)
    if app != "sonarr":
        return False
    cfg = core.load_config()
    url, key = connection(cfg, "sonarr")

    def fetch():
        records = arr_notify.call(url, key, "queue?pageSize=500&includeEpisode=true").get("records", [])
        return [{"series": record.get("seriesId"),
                 "season": record.get("seasonNumber", (record.get("episode") or {}).get("seasonNumber"))}
                for record in records]
    try:
        queue = cached("sonarr-queue", QUEUE_CACHE_SECONDS, fetch)
    except Exception:
        return False                    # can't ask Sonarr: don't hold the file up
    return any(entry["series"] == show["id"] and entry["season"] == int(season.group(1)) for entry in queue)


# ------------------------------------------------------------------ tags ---
def tag_id(url, key, label, create=True):
    for tag in arr_notify.call(url, key, "tag"):
        if tag["label"].lower() == label.lower():
            return tag["id"]
    return arr_notify.call(url, key, "tag", {"label": label})["id"] if create else None


def tag_encoded(paths, dry_run=False):
    """Add the tag from Settings (default "macenc-encoded") to the movies/shows these files belong to.
    Returns log messages. Only adds a tag; nothing else about the movie or show changes."""
    cfg = core.load_config()
    label = (cfg["arr"].get("tag") or "macenc-encoded").strip()
    wanted = {"radarr": {}, "sonarr": {}}
    for path in paths:
        app, item = find_item(path)
        if item:
            wanted[app][item["id"]] = item["title"]
    messages = []
    for app, items in wanted.items():
        url, key = connection(cfg, app)
        if not items or not url:
            continue
        if dry_run:
            messages.append(f"{app}: would tag {len(items)} with {label}")
            continue
        try:
            the_tag = tag_id(url, key, label)
            editor, ids = ("movie/editor", "movieIds") if app == "radarr" else ("series/editor", "seriesIds")
            request = urllib.request.Request(f"{url.rstrip('/')}/api/v3/{editor}", method="PUT",
                                             data=json.dumps({ids: list(items), "tags": [the_tag], "applyTags": "add"}).encode(),
                                             headers={"X-Api-Key": key, "Content-Type": "application/json"})
            urllib.request.urlopen(request, timeout=60).read()
            names = ", ".join(list(items.values())[:3]) + (f" and {len(items) - 3} more" if len(items) > 3 else "")
            messages.append(f"{app}: tagged {names} with {label}")
        except Exception as e:
            messages.append(f"{app}: tagging failed ({e})")
    return messages


# ------------------------------------------------------------------ x265 ---
def x265_status():
    """How each quality profile in use scores x265 releases. Read only: on this install the scores
    come from Recyclarr (TRaSH guides), which would overwrite any change made here on its next sync."""
    cfg = core.load_config()
    result = []
    for app in ("radarr", "sonarr"):
        url, key = connection(cfg, app)
        if not url:
            continue
        try:
            profiles = arr_notify.call(url, key, "qualityprofile")
            items = arr_notify.call(url, key, "movie" if app == "radarr" else "series")
        except Exception as e:
            result.append({"app": app, "error": str(e)})
            continue
        in_use = {}
        for item in items:
            in_use[item.get("qualityProfileId")] = in_use.get(item.get("qualityProfileId"), 0) + 1
        for profile in profiles:
            if profile["id"] not in in_use:
                continue
            scores = {item["name"]: item["score"] for item in profile.get("formatItems", [])
                      if "x265" in item["name"].lower() or "hevc" in item["name"].lower()}
            result.append({"app": app, "profile": profile["name"], "titles": in_use[profile["id"]], "scores": scores,
                           "prefers_x265": any(score > 0 for score in scores.values())})
    return result


# ---------------------------------------------------------------- bazarr ---
def tell_bazarr(path):
    """Ask Bazarr to rescan the movie/show the new file belongs to, then re-sync its subtitles to the
    new file (Settings → Integrations → Bazarr). Returns a log message ("" if Bazarr isn't set up)."""
    cfg = core.load_config()
    bazarr = cfg.get("bazarr") or {}
    if not bazarr.get("enabled") or not bazarr.get("url") or not bazarr.get("api_key"):
        return ""
    app, item = find_item(path)
    if not item:
        return "bazarr: this file isn't in Radarr/Sonarr, nothing to tell Bazarr"
    endpoint, id_name = ("movies", "radarrid") if app == "radarr" else ("series", "seriesid")
    try:
        for action in ("scan-disk", "sync"):
            request = urllib.request.Request(f"{bazarr['url'].rstrip('/')}/api/{endpoint}", method="PATCH",
                                             data=urllib.parse.urlencode({id_name: item["id"], "action": action}).encode(),
                                             headers={"X-API-KEY": bazarr["api_key"]})
            urllib.request.urlopen(request, timeout=30).read()
        return f"bazarr: subtitles re-checked for {item['title']}"
    except Exception as e:
        return f"bazarr: request failed ({e})"


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "tag-all":
        for message in tag_encoded(list(core.read_done()), dry_run="--dry-run" in sys.argv):
            print(message)
    elif command == "x265":
        print(json.dumps(x265_status(), indent=1))
    else:
        print(__doc__)
