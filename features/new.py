"""New tab, as a feature (1.24.0; a feature since 1.25.0): what Radarr and Sonarr downloaded lately, and when macenc gets to it.

Adds: the "New" tab (web/features/new.html/.js/.css), GET /api/new?days=N, and a setting for how far back it looks.

  new_arrivals(workers_now, days)   {"movies": [...], "tv": [...]} for the "New" tab
  encode_speeds()                   how many seconds each GPU needs per GB, measured from encode.log

Each item is one file, with a state:
  downloading   still in Radarr's/Sonarr's download queue (qBittorrent)
  importing     downloaded, Radarr/Sonarr is copying it into the library
  waiting       in macenc's queue; "start" and "takes" estimate when it hits a GPU and for how long
  encoding      on a GPU now
  done          encoded (before/after size)
  skipped       checked and not encoded, with the reason
  not_queued    in the library but not in macenc's queue yet (the hourly scan will find it)
  gone          the file isn't there any more (replaced by an upgrade, or deleted)

Read only: this asks Radarr/Sonarr for their queue and history and never changes anything there.
Radarr/Sonarr being optional, every part returns empty lists when they aren't set up.
"""
import datetime, os, re, statistics, time

import macenc_core as core
import macenc_features as features
from macenc_features import Feature
import arr_notify
import arr_extras

ARR_CACHE_SECONDS = 60           # Radarr/Sonarr queue and history: asked at most once a minute
DEFAULT_SECONDS_PER_GB = 150     # used until a GPU has finished a few files of that resolution
SIZE_UNITS = {"K": 1e3, "M": 1e6, "G": 1e9, "T": 1e12}
LOG_LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) \[(\w+)\] (\S+) ?(.*)$")
QUEUE_SKIP = re.compile(r"^skip \((.*)\): (/.*)$")


# ------------------------------------------------------- encode speeds ---
def read_size(text):
    """'1.4G' → 1400000000 (the sizes numfmt writes in encode.log)."""
    match = re.match(r"^([\d.]+)([KMGT]?)", text)
    return float(match.group(1)) * SIZE_UNITS.get(match.group(2), 1) if match else 0


def resolution_class(text):
    """'4K', '1080p' or '720p' from a resolution label, quality name or file name."""
    text = (text or "").lower()
    if "4k" in text or "2160" in text or "uhd" in text:
        return "4K"
    if "720" in text or "480" in text or "576" in text or "sd" == text:
        return "720p"
    return "1080p"


_speed_cache = {"mtime": None, "data": None}


def encode_speeds():
    """Read encode.log once (again only when it changed). Returns
    {"per_gb": {worker: {res: seconds per GB}}, "finished": {path: time}, "skips": {path: reason}}.
    A job's time runs from its first line (QUEUE picked up / UPLOAD / ENCODE) to DONE, so the 3090 Ti's
    upload and download over the network are included, as they are in real life."""
    try:
        mtime = core.LOG.stat().st_mtime
    except OSError:
        return {"per_gb": {}, "finished": {}, "skips": {}}
    if _speed_cache["mtime"] == mtime:
        return _speed_cache["data"]
    job_start, job_res, samples, finished, skips = {}, {}, {}, {}, {}
    with open(core.LOG, errors="replace") as log:
        for line in log:
            match = LOG_LINE.match(line.rstrip("\n"))
            if not match:
                continue
            stamp, worker, word, rest = match.groups()
            try:
                when = time.mktime(time.strptime(stamp, "%Y-%m-%d %H:%M:%S"))
            except ValueError:
                continue
            if word == "QUEUE":
                skip = QUEUE_SKIP.match(rest)
                if skip:
                    skips[skip.group(2)] = skip.group(1)
                elif rest.startswith("picked up:"):
                    job_start.setdefault(worker, (when, rest.split(": ", 1)[1]))
            elif word == "UPLOAD" and ": /" in rest:
                job_start.setdefault(worker, (when, "/" + rest.split(": /", 1)[1]))
            elif word == "ENCODE" and "] /" in rest:
                job_start.setdefault(worker, (when, "/" + rest.split("] /", 1)[1]))
                job_res[worker] = resolution_class(rest.split("]")[0])
            elif word == "DONE" and worker in job_start:
                started, path = job_start.pop(worker)
                size = read_size(rest)
                if size > 0.2e9 and when > started:
                    samples.setdefault(worker, {}).setdefault(job_res.get(worker, "1080p"), []).append((when - started) / (size / 1e9))
                finished[path] = when
            elif word in ("SKIP", "FAIL"):
                job_start.pop(worker, None)
    per_gb = {worker: {res: statistics.median(values[-40:]) for res, values in by_res.items() if len(values) >= 3}
              for worker, by_res in samples.items()}
    data = {"per_gb": per_gb, "finished": finished, "skips": skips}
    _speed_cache.update(mtime=mtime, data=data)
    return data


def seconds_for(worker, res, size, per_gb):
    """Estimated wall time for one file on one GPU."""
    worker_speeds = per_gb.get(worker) or {}
    rate = worker_speeds.get(res)
    if rate is None:                      # this GPU hasn't done that resolution yet: use another estimate
        others = [speeds[res] for speeds in per_gb.values() if res in speeds] or list(worker_speeds.values())
        rate = statistics.median(others) if others else DEFAULT_SECONDS_PER_GB
    return rate * size / 1e9


# ----------------------------------------------------- queue planning ---
def plan_queue(workers_now, queue, per_gb, now):
    """Pretend the running GPUs work through macenc's queue in order (what pick() does: the queue comes
    before the backlog). Returns {path: {"start", "takes", "worker"}}. Workers that are stopped, paused
    or offline get nothing, so if none is running every estimate is None.
    Also returns free_at {worker: time it finishes everything queued}, for files still downloading."""
    free_at = {}
    for worker in workers_now:
        if worker.get("state") not in ("running", "idle"):
            continue
        current = worker.get("current") or {}
        remaining = current.get("eta")
        if remaining is None and current.get("file"):      # uploading/checking: guess from the file size
            try:
                remaining = seconds_for(worker["name"], resolution_class(current.get("res")), os.path.getsize(current["file"]), per_gb) \
                    - (now - current.get("started", now))
            except OSError:
                remaining = 0
        free_at[worker["name"]] = now + max(0, remaining or 0) + (30 if current else 0)
    plan = {}
    for item in queue:
        try:
            size = os.path.getsize(item["file"])
        except OSError:
            continue
        res = item.get("res") or resolution_class(item["name"])
        worker = min(free_at, key=free_at.get)
        # a just-imported file must sit still for SETTLE_SECONDS before it's picked
        start = max(free_at[worker], (item.get("mtime") or 0) + core.SETTLE_SECONDS)
        takes = seconds_for(worker, res, size, per_gb)
        plan[item["file"]] = {"start": start, "takes": takes, "worker": worker}
        free_at[worker] = start + takes
    return plan, free_at


# ------------------------------------------------------ Radarr/Sonarr ---
def iso_time(text):
    try:
        return datetime.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None


def arr_downloads(app):
    """Radarr's/Sonarr's download queue (what qBittorrent is fetching for it)."""
    def fetch():
        url, key = arr_extras.connection(core.load_config(), app)
        if not url:
            return []
        extra = "includeMovie=true" if app == "radarr" else "includeSeries=true&includeEpisode=true"
        return arr_notify.call(url, key, f"queue?pageSize=200&{extra}").get("records", [])
    return arr_extras.cached(f"new-{app}-queue", ARR_CACHE_SECONDS, fetch)


def arr_imports(app, days):
    """Files Radarr/Sonarr imported into the library in the last `days` days (history event 3)."""
    def fetch():
        url, key = arr_extras.connection(core.load_config(), app)
        if not url:
            return []
        extra = "&includeMovie=true" if app == "radarr" else "&includeSeries=true&includeEpisode=true"
        records, page, oldest = [], 1, time.time() - days * 86400
        while page <= 10:                              # 10 pages of 100 is plenty for a few weeks
            result = arr_notify.call(url, key, f"history?page={page}&pageSize=100&sortKey=date&sortDirection=descending&eventType=3{extra}")
            batch = result.get("records", [])
            records += [record for record in batch if (iso_time(record.get("date")) or 0) >= oldest]
            if len(batch) < 100 or (iso_time(batch[-1].get("date")) or 0) < oldest:
                break
            page += 1
        return records
    return arr_extras.cached(f"new-{app}-history-{days}", ARR_CACHE_SECONDS, fetch)


def title_of(app, record):
    if app == "radarr":
        movie = record.get("movie") or {}
        return f'{movie.get("title") or record.get("sourceTitle", "")}' + (f' ({movie["year"]})' if movie.get("year") else "")
    series, episode = record.get("series") or {}, record.get("episode") or {}
    label = ""
    if episode.get("seasonNumber") is not None:
        label = f' S{episode["seasonNumber"]:02d}E{episode.get("episodeNumber", 0):02d}'
    name = f' – {episode["title"]}' if episode.get("title") else ""
    return f'{series.get("title") or record.get("sourceTitle", "")}{label}{name}'


def details_of(app, record):
    """What the details page needs to open this title (1.28.0): movie=<id> or show=<id>."""
    item_id = record.get("movieId") if app == "radarr" else record.get("seriesId")
    return (f"movie={item_id}" if app == "radarr" else f"show={item_id}") if item_id else ""


def poster_of(app, record, thumbnails):
    """Query for the dashboard's /api/poster (the movie's or show's poster), or '' when thumbnails are off."""
    item_id = record.get("movieId") if app == "radarr" else record.get("seriesId")
    if not thumbnails or not item_id:
        return ""
    return f"id={item_id}" if app == "radarr" else f"tv=1&id={item_id}"


def quality_of(record):
    return ((record.get("quality") or {}).get("quality") or {}).get("name", "")


# --------------------------------------------------------- the page ---
def new_arrivals(workers_now, days=14):
    """Everything the New tab shows. workers_now: the dashboard's worker list (state, current file, eta)."""
    now = time.time()
    days = max(1, min(int(days or 14), 60))
    speeds = encode_speeds()
    done, skipped = core.read_done(), core.read_skipped()
    skipped = {**speeds["skips"], **skipped}
    with core.db() as con:
        queue = core.queue_items(con)
        verdicts = dict(con.execute("SELECT path, verdict FROM files").fetchall())
    encoding = {(worker.get("current") or {}).get("file"): worker for worker in workers_now if worker.get("current")}
    path_map = core.pathmap()
    thumbnails = core.load_config().get("library", {}).get("thumbnails", True)
    tv_folders = tuple(folder.rstrip("/") + "/" for folder in core.load_config()["watch_folders"].get("tv", []))
    result, errors, queue_quality = {"movies": [], "tv": []}, [], {}

    items_by_kind = {"movies": [], "tv": []}
    for app, kind in (("radarr", "movies"), ("sonarr", "tv")):
        try:
            downloads, imports = arr_downloads(app), arr_imports(app, days)
        except Exception as error:      # Radarr/Sonarr down or not set up: the other one still shows
            errors.append(f"{app.capitalize()}: {error}")
            continue
        for record in downloads:
            size, left = record.get("size") or 0, record.get("sizeleft") or 0
            state = "importing" if record.get("trackedDownloadState") in ("importPending", "importing") else "downloading"
            messages = [message for status in record.get("statusMessages") or [] for message in status.get("messages") or []]
            if record.get("status") == "warning" and state == "downloading" and not messages:
                messages = ["Stalled: no one is sending this file right now (qBittorrent keeps trying)."]
            if record.get("status") == "queued":
                messages = messages or ["Waiting its turn in qBittorrent."]
            items_by_kind[kind].append({
                "title": title_of(app, record), "state": state, "quality": quality_of(record),
                "res": resolution_class(quality_of(record)), "size": size,
                "percent": round(100 * (size - left) / size, 1) if size else 0,
                "download_eta": iso_time(record.get("estimatedCompletionTime")) if record.get("estimatedCompletionTime") else None,
                "added": iso_time(record.get("added")), "detail": " ".join(messages[:2]),
                "client": record.get("downloadClient", ""), "file": None, "poster": poster_of(app, record, thumbnails), "details": details_of(app, record)})
        for record in imports:
            data = record.get("data") or {}
            host_path = core.to_host(data.get("importedPath") or "", path_map)
            item = {"title": title_of(app, record), "quality": quality_of(record), "res": resolution_class(quality_of(record)),
                    "added": iso_time(record.get("date")), "file": host_path, "name": os.path.basename(host_path),
                    "copied_from": core.to_host(data.get("droppedPath") or "", path_map),
                    "detail": "", "size": None, "poster": poster_of(app, record, thumbnails), "details": details_of(app, record)}
            try:
                item["size"] = os.path.getsize(host_path)
                item["mtime"] = os.path.getmtime(host_path)
            except OSError:
                pass
            queue_quality[host_path] = item["res"]
            items_by_kind[kind].append(item)

    for entry in queue:                      # resolution from Radarr/Sonarr makes the estimate better
        entry["res"] = queue_quality.get(entry["file"]) or resolution_class(entry["name"])
        try:
            entry["mtime"] = os.path.getmtime(entry["file"])
        except OSError:
            entry["mtime"] = 0
    plan, free_at = plan_queue(workers_now, queue, speeds["per_gb"], now)
    gpu_names = {worker["name"]: worker.get("card") or worker["name"] for worker in workers_now}
    for estimate in plan.values():
        estimate["worker"] = gpu_names.get(estimate["worker"], estimate["worker"])
    queued = {entry["file"]: position for position, entry in enumerate(queue, 1)}

    for kind, items in items_by_kind.items():
        seen = set()
        for item in items:
            path = item.get("file")
            if path:
                if path in seen:          # imported twice (upgrade with the same name): show it once
                    continue
                seen.add(path)
                describe(item, path, done, skipped, verdicts, encoding, queued, plan, speeds, tv_folders)
            elif free_at and item.get("size"):
                # still downloading: it joins the end of the queue once it's downloaded, copied in and settled
                worker = min(free_at, key=free_at.get)
                item["takes"] = seconds_for(worker, item["res"], item["size"], speeds["per_gb"])
                # no finish time (stalled or waiting in qBittorrent): how long after it's in until a GPU takes it
                item["wait_after"] = max(0, free_at[worker] - now) + core.SETTLE_SECONDS + 300
                if item.get("download_eta"):
                    ready = max(item["download_eta"], now) + core.SETTLE_SECONDS + 300
                    item["start"] = max(ready, free_at[worker])
            result[kind].append(item)
        result[kind].sort(key=lambda entry: (entry["state"] not in ("downloading", "importing"), -(entry.get("added") or 0)))

    running = [worker["name"] for worker in workers_now if worker.get("state") in ("running", "idle")]
    return dict(result, now=now, days=days, errors=errors, running=running,
                speeds={worker: {res: round(rate) for res, rate in by_res.items()} for worker, by_res in speeds["per_gb"].items()})


def describe(item, path, done, skipped, verdicts, encoding, queued, plan, speeds, tv_folders):
    """Fill in state/detail/start/takes for one imported file."""
    if path in encoding:
        worker = encoding[path]
        current = worker.get("current") or {}
        item.update(state="encoding", worker=worker.get("card") or worker["name"], percent=current.get("percent"),
                    takes=current.get("eta"), start=current.get("started"),
                    detail={"upload": "Sending to the other PC", "download": "Fetching the result back",
                            "check": "Checking the result"}.get(current.get("phase"), ""))
    elif path in done:
        before, after = done[path]
        item.update(state="done", before=before, after=after, finished=speeds["finished"].get(path))
    elif path in queued:
        estimate = plan.get(path) or {}
        item.update(state="waiting", position=queued[path], start=estimate.get("start"), takes=estimate.get("takes"),
                    worker=estimate.get("worker"))
        if path.startswith(tv_folders) and arr_extras.season_still_arriving(path):
            item["detail"] = "Waiting for the rest of this season to download first."
    elif not os.path.exists(path):
        item.update(state="gone", detail="This file isn't there any more (probably replaced by a better copy).")
    elif path in skipped:
        item.update(state="skipped", detail=skipped[path])
    elif verdicts.get(path) == "small":
        item.update(state="skipped", detail="Checked: already small enough, or a kind macenc leaves alone.")
    elif verdicts.get(path) == "backlog":
        item.update(state="waiting", detail="In the backlog (the big list), not the queue.")
    else:
        item.update(state="not_queued", detail="Not in macenc's queue yet: the hourly scan will pick it up.")


def api_new(query):
    """GET /api/new?days=N (N: 1-60; without it, the setting below)."""
    days = (query.get("days") or [""])[0]
    workers_now = features.service("workers", [])
    return new_arrivals(workers_now, int(days) if days.isdigit() else core.load_config()["new_tab"]["days"])


FEATURE = Feature(
    name="new", title="New tab",
    description="Movies and TV shows Radarr/Sonarr brought in lately, with about when each reaches a GPU and how long it takes.",
    settings="new_tab", defaults={"days": 14},
    fields=[{"key": "days", "type": "int", "min": 1, "max": 60, "label": "Days the New tab looks back by default",
             "help": "The tab's own drop-down can still pick 3, 7, 14 or 30 days."}],
    settings_page="library",
    get={"/api/new": api_new},
    tab={"label": "New", "after": "dash"},
)
