"""Stats page (1.32.0): what macenc has done, per library, per GPU and per day, with a CSV download.

Built from done.tsv (each encode: path, size before, size after) and encode.log (which GPU did it, when it
started and finished). Worked out again at most once a minute. GET /api/stats → JSON, GET /api/stats/csv → a
spreadsheet of every encode. features/api_access.py offers the same numbers to other apps with a token.
"""
import csv, io, os, re, threading, time

from macenc_features import Feature, Raw

LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) \[([^\]]+)\] (ENCODE|DONE) (.*)$")
_cache = {"key": None, "result": None}
_lock = threading.Lock()


def library_of(path, cfg):
    """("Movies"|"TV", its library folder): the first folder inside its watch folder (like /mnt/movies/Animation),
    or the watch folder itself for files right in it."""
    for kind, label in (("movies", "Movies"), ("tv", "TV")):
        for folder in cfg["watch_folders"].get(kind, []):
            folder = folder.rstrip("/")
            if path.startswith(folder + "/"):
                inside = path[len(folder) + 1:].split("/")
                return label, folder + "/" + inside[0] if len(inside) > 2 else folder
    return "Other", os.path.dirname(os.path.dirname(path))


def gpu_label(worker_id, cfg):
    """A GPU's name; the id itself for a GPU that has been removed since (its encodes are still in the log)."""
    import macenc_core as core
    return core.worker_label(worker_id, cfg) if worker_id in core.workers(cfg) else worker_id


def log_encodes():
    """{final path (as far as the log knows it): {"worker", "started", "finished"}} from ENCODE … DONE pairs."""
    import macenc_core as core
    found, current = {}, {}
    try:
        log = open(core.LOG, errors="replace")
    except OSError:
        return found
    with log:
        for line in log:
            match = LINE.match(line)
            if not match:
                continue
            stamp, worker, what, rest = match.groups()
            at = time.mktime(time.strptime(stamp, "%Y-%m-%d %H:%M:%S"))
            if what == "ENCODE" and "/" in rest:
                current[worker] = (rest[rest.index("/"):].strip(), at)
            elif what == "DONE" and worker in current:
                source, started = current.pop(worker)
                final = os.path.splitext(source)[0] + ".mkv"
                found[final] = {"worker": worker, "started": started, "finished": at}
                found.setdefault(source, found[final])
    return found


def rows(cfg):
    """One row per encode in done.tsv, with its library and (when the log knows it) GPU and times."""
    import macenc_core as core
    from_log = log_encodes()
    result = []
    for path, (before, after) in core.read_done().items():
        library, folder = library_of(path, cfg)
        known = from_log.get(path, {})
        result.append({"path": path, "library": library, "folder": folder, "before": before, "after": after,
                       "saved": before - after, "worker": known.get("worker", ""), "started": known.get("started"),
                       "finished": known.get("finished")})
    return result


def compute():
    import macenc_core as core, macenc_features
    cfg = core.load_config()
    all_rows = rows(cfg)
    now = time.time()

    def group(key_of):
        groups = {}
        for row in all_rows:
            key = key_of(row)
            if key is None:
                continue
            entry = groups.setdefault(key, {"files": 0, "before": 0, "after": 0, "seconds": 0, "timed": 0})
            entry["files"] += 1; entry["before"] += row["before"]; entry["after"] += row["after"]
            if row["started"] and row["finished"]:
                entry["seconds"] += row["finished"] - row["started"]; entry["timed"] += 1
        return groups

    libraries = group(lambda row: row["folder"])
    gpus = group(lambda row: row["worker"] or None)
    days = group(lambda row: time.strftime("%Y-%m-%d", time.localtime(row["finished"]))
                 if row["finished"] and now - row["finished"] < 30 * 86400 else None)
    week = [row for row in all_rows if row["finished"] and now - row["finished"] < 7 * 86400]
    per_day = len(week) / 7
    backlog = macenc_features.service("backlog")       # the dashboard's cached backlog list, else work it out
    if backlog is None:
        backlog = core.backlog(cfg)
    waiting = len(backlog) + len(core.queue_items())
    total_before = sum(row["before"] for row in all_rows)
    total_after = sum(row["after"] for row in all_rows)
    share_saved = 1 - total_after / total_before if total_before else 0
    backlog_bytes = sum(item.get("size", 0) for item in backlog)
    return {
        "totals": {"files": len(all_rows), "before": total_before, "after": total_after, "saved": total_before - total_after,
                   "share_saved": share_saved},
        "libraries": [dict(value, folder=key, kind=library_of(key + "/x/y", cfg)[0]) for key, value in sorted(libraries.items())],
        "gpus": [dict(value, worker=key, label=gpu_label(key, cfg)) for key, value in sorted(gpus.items())],
        "days": [dict(value, day=key) for key, value in sorted(days.items())],
        "forecast": {"waiting": waiting, "per_day": per_day, "days_left": waiting / per_day if per_day else None,
                     "backlog_bytes": backlog_bytes, "expected_saving": backlog_bytes * share_saved},
        "biggest": sorted(({"path": row["path"], "saved": row["saved"], "before": row["before"], "after": row["after"]}
                           for row in all_rows), key=lambda row: -row["saved"])[:10],
        "made": now,
    }


def cached():
    import macenc_core as core
    try:
        key = (core.DONE.stat().st_mtime, core.LOG.stat().st_size, int(time.time() // 60))
    except OSError:
        key = int(time.time() // 60)
    with _lock:
        if _cache["key"] != key:
            _cache.update(key=key, result=compute())
        return _cache["result"]


def api_stats(query):
    return cached()


def api_csv(query):
    """GET /api/stats/csv → every encode as a spreadsheet (opens in Excel, Numbers, LibreOffice)."""
    import macenc_core as core
    cfg = core.load_config()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["file", "folder", "library", "size before (bytes)", "size after (bytes)", "saved (bytes)", "saved %",
                     "GPU", "started", "finished", "minutes"])
    stamp = lambda seconds: time.strftime("%Y-%m-%d %H:%M", time.localtime(seconds)) if seconds else ""
    for row in sorted(rows(cfg), key=lambda row: row["finished"] or 0):
        minutes = round((row["finished"] - row["started"]) / 60, 1) if row["started"] and row["finished"] else ""
        writer.writerow([row["path"], row["folder"], row["library"], row["before"], row["after"], row["saved"],
                         round(100 * row["saved"] / row["before"], 1) if row["before"] else "",
                         gpu_label(row["worker"], cfg) if row["worker"] else "", stamp(row["started"]),
                         stamp(row["finished"]), minutes])
    name = f"macenc-encodes-{time.strftime('%Y-%m-%d')}.csv"
    return Raw(output.getvalue().encode("utf-8-sig"), "text/csv", [("Content-Disposition", f'attachment; filename="{name}"')])


FEATURE = Feature(
    name="stats", title="Stats",
    description="What macenc has done: space saved per library, per GPU and per day, with a forecast and a CSV download.",
    get={"/api/stats": api_stats, "/api/stats/csv": api_csv},
    tab={"label": "Stats", "after": "media"},       # top-level, right after the Media parent (Music is inside it, 1.65.0)
)
