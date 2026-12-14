"""Details page (1.28.0): click a movie or show anywhere on the dashboard to see everything about it.

/api/details?path=<file> | ?movie=<Radarr id> | ?show=<Sonarr id> answers with:
  - what Radarr or Sonarr knows (title, year, overview, ratings, genres, runtime, studio/network, ids for links)
  - the file(s): resolution, codec, HDR, audio, size, quality, and macenc's state for each
  - for a show: every season and episode, with which ones are encoded, waiting or skipped
  - macenc's history for the title from encode.log (encoded on which GPU, sizes, quality check, failures)
The page itself is web/features/details.html/.js/.css; it has no tab button (opened by clicking).
"""
import os, re, time

from macenc_features import Feature

HISTORY_WORDS = re.compile(r"\] (ENCODE|UPLOAD|DOWNLOAD|QUALITY|DONE|FAIL|GPU ERROR|AUDIO|QUEUE skip|Lost|Upload failed|Download failed|Stopped|GPU decode failed)")
LINE = re.compile(r"^(\S+ \S+) \[(\w+)\] (.*)$")


def history(paths, limit=40):
    """encode.log lines about these files, oldest first: [{at, worker, text, file}].
    DONE / QUALITY lines don't name the file, so each worker's last ENCODE/UPLOAD line tells which file they're about."""
    import macenc_core as core
    wanted, current, events = set(paths), {}, []
    try:
        log_file = core.LOG.open(errors="replace")
    except OSError:
        return []
    with log_file:
        for line in log_file:
            match = LINE.match(line.rstrip("\n"))
            if not match or not HISTORY_WORDS.search(line):
                continue
            at, worker, text = match.groups()
            named = next((path for path in wanted if path in text), None)
            if named and re.match(r"(ENCODE|UPLOAD|AUDIO|QUEUE)", text):
                current[worker] = named
            elif re.match(r"(ENCODE|UPLOAD|AUDIO)", text):
                current[worker] = None              # this worker moved on to another file
            path = named or current.get(worker)
            if path:
                text = text.replace(path, "").replace("QUEUE skip", "Skipped").strip(" :")
                events.append({"at": at, "worker": worker, "text": text, "file": os.path.basename(path)})
                if text.startswith(("DONE", "FAIL", "Skipped")):
                    current[worker] = None
    return events[-limit:]


def file_state(path, lists):
    """macenc's state for one file: {status, detail, before, after, score}."""
    import macenc_library as library
    done, skipped, candidates, queued, claimed, scores = lists
    status, detail = library._status(path, done, skipped, candidates, queued, claimed)
    state = {"status": status, "detail": detail if status == "skipped" else ""}
    if path in done:
        state["before"], state["after"] = done[path]
    if path in scores:
        state["score"] = scores[path]
    return state


def macenc_lists():
    import macenc_core as core
    try:
        with core.db() as con:
            scores = {path: {"method": method, "score": score, "low": bool(low)}
                      for path, method, score, low in con.execute("SELECT path, method, score, low FROM quality_scores")}
    except Exception:
        scores = {}
    return (core.read_done(), core.read_skipped(), {item["path"] for item in core.read_candidates()},
            {entry["file"] for entry in core.queue_items()}, core.claimed_paths(), scores)


def movie_details(movie_id):
    import macenc_library as library
    movie = next((item for item in library.movies() if item["id"] == movie_id), None)
    if not movie:
        return {"error": "Radarr doesn't know this movie (deleted?)."}
    answer = dict(movie, kind="movie", poster=f"id={movie_id}")
    if movie["file"]:
        answer["state"] = file_state(movie["file"], macenc_lists())
        answer["history"] = history([movie["file"]])
    return answer


def episode_label(episode):
    return f"S{episode.get('seasonNumber', 0):02d}E{episode.get('episodeNumber', 0):02d}"


def show_details(series_id, clicked=""):
    import macenc_core as core, macenc_library as library
    show = next((item for item in library.shows() if item["id"] == series_id), None)
    if not show:
        return {"error": "Sonarr doesn't know this show (deleted?)."}
    cfg, maps, lists = core.load_config(), core.pathmap(), macenc_lists()
    episodes = library._request(cfg, "GET", f"/api/v3/episode?seriesId={series_id}", app="sonarr")
    files = {item["id"]: item for item in library._request(cfg, "GET", f"/api/v3/episodefile?seriesId={series_id}", app="sonarr")}
    seasons, paths = {}, []
    for episode in sorted(episodes, key=lambda e: (e.get("seasonNumber", 0), e.get("episodeNumber", 0))):
        episode_file = files.get(episode.get("episodeFileId") or 0) or {}
        path = core.to_host(episode_file["path"], maps) if episode_file.get("path") else ""
        media = episode_file.get("mediaInfo") or {}
        row = {"label": episode_label(episode), "title": episode.get("title", ""), "aired": (episode.get("airDate") or ""),
               "overview": episode.get("overview", ""), "file": path, "size": episode_file.get("size") or 0,
               "quality": ((episode_file.get("quality") or {}).get("quality") or {}).get("name", ""),
               "codec": (media.get("videoCodec") or "").upper().replace("H265", "HEVC").replace("X265", "HEVC"),
               "res": media.get("resolution", ""), "monitored": bool(episode.get("monitored"))}
        if path:
            row.update(file_state(path, lists))
            paths.append(path)
        else:
            row["status"] = "missing"
        seasons.setdefault(episode.get("seasonNumber", 0), []).append(row)
    answer = dict(show, kind="show", poster=f"tv=1&id={series_id}", clicked=clicked,
                  episode_seasons=[{"n": number, "episodes": rows} for number, rows in sorted(seasons.items(), key=lambda s: (s[0] == 0, s[0]))])
    answer["history"] = history(paths)
    return answer


def api_details(query):
    import arr_extras, macenc_library as library
    first = lambda name: (query.get(name) or [""])[0]
    path, clicked = first("path"), ""
    try:
        if path:
            app, item = arr_extras.find_item(path)
            if not item:            # a file Radarr/Sonarr doesn't know: show what macenc knows about it
                return {"kind": "file", "title": os.path.basename(path), "file": path,
                        "state": file_state(path, macenc_lists()), "history": history([path]),
                        "note": "Radarr/Sonarr don't know this file (or aren't set up), so there's no more information."}
            if app == "radarr":
                return movie_details(item["id"])
            return show_details(item["id"], clicked=path)
        if first("movie"):
            return movie_details(int(first("movie")))
        if first("show"):
            return show_details(int(first("show")))
    except library.LibraryError as error:
        return {"error": str(error)}
    except ValueError:
        pass
    return {"error": "Nothing to show: no movie, show or file given."}


FEATURE = Feature(
    name="details", title="Details page",
    description=("Click a movie or show (a poster, a title) anywhere on the dashboard to open its own page: what Radarr "
                 "or Sonarr knows about it, the files, every episode of a show, and what macenc did with it. "
                 "The links to Radarr/Sonarr use their addresses from Integrations; set other ones here if those only work on this PC."),
    settings="details", defaults={"radarr_link": "", "sonarr_link": ""},
    fields=[
        {"key": "radarr_link", "type": "url", "label": "Radarr address for links (optional)", "placeholder": "https://radarr.example.com",
         "help": "Leave empty to use the address from Settings → Integrations."},
        {"key": "sonarr_link", "type": "url", "label": "Sonarr address for links (optional)", "placeholder": "https://sonarr.example.com"},
    ],
    settings_page="library",
    get={"/api/details": api_details},
    tab={"label": "Details", "hidden": True},
)
