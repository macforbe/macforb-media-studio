#!/usr/bin/env python3
"""Dashboard numbers built from the history (since 1.20.0):

  finish_estimate(backlog_bytes)  when the backlog will be done at the pace of the last 7 days
  savings_chart(weeks)            space saved per week, split into Movies and TV, plus the
                                  electricity cost per TB saved
Both read encode.log (when each encode started and finished, via macenc_power.encode_runs) and
done.tsv (exact sizes). The web service keeps the result for 5 minutes.
"""
import datetime as dt, os, sys, time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import macenc_core as core  # noqa: E402
import macenc_power as power  # noqa: E402

PACE_DAYS = 7


def finished_encodes():
    """[{worker, file, start, end, before, after, kind}] for every encode with known sizes.
    kind is "movies" or "tv" (which kind of watch folder the file is in)."""
    done = core.read_done()
    cfg = core.load_config()
    tv_folders = [folder.rstrip("/") + "/" for folder in cfg["watch_folders"].get("tv", [])]
    result = []
    for worker, file, start, end in power.encode_runs():
        sizes = done.get(file) or done.get(os.path.splitext(file)[0] + ".mkv")
        if not sizes:
            continue                       # skipped, failed or a dry run
        result.append({"worker": worker, "file": file, "start": start, "end": end, "before": sizes[0], "after": sizes[1],
                       "kind": "tv" if any(file.startswith(folder) for folder in tv_folders) else "movies"})
    return result


def finish_estimate(backlog_bytes, encodes=None):
    """At the pace of the last 7 days (originals' size finished per day, all GPUs together, including
    the hours they were off), how long the backlog still takes. None until there is a pace."""
    encodes = finished_encodes() if encodes is None else encodes
    since = time.time() - PACE_DAYS * 86400
    recent = [encode for encode in encodes if encode["end"] >= since]
    if not recent or not backlog_bytes:
        return None
    first = min(encode["start"] for encode in recent)
    days_measured = max(1.0, (time.time() - max(first, since)) / 86400)
    per_day = sum(encode["before"] for encode in recent) / days_measured
    days_left = backlog_bytes / per_day
    return {"per_day": per_day, "days": days_left, "finish": time.time() + days_left * 86400,
            "backlog_bytes": backlog_bytes, "measured_days": round(days_measured, 1), "files": len(recent)}


def savings_chart(weeks=12, encodes=None):
    """Space saved per week (Monday to Sunday), newest last, split into movies and TV."""
    encodes = finished_encodes() if encodes is None else encodes
    today = dt.date.today()
    this_monday = today - dt.timedelta(days=today.weekday())
    mondays = [this_monday - dt.timedelta(weeks=n) for n in range(weeks - 1, -1, -1)]
    bars = {monday: {"week": monday.isoformat(), "movies": 0, "tv": 0, "files": 0} for monday in mondays}
    for encode in encodes:
        day = dt.date.fromtimestamp(encode["end"])
        monday = day - dt.timedelta(days=day.weekday())
        if monday in bars:
            bars[monday][encode["kind"]] += encode["before"] - encode["after"]
            bars[monday]["files"] += 1
    saved_total = sum(encode["before"] - encode["after"] for encode in encodes)
    try:
        with power.db() as con:
            cost = con.execute("SELECT COALESCE(SUM(cost), 0) FROM power_log").fetchone()[0]
    except Exception:
        cost = 0
    return {"weeks": [bars[monday] for monday in mondays], "saved_total": saved_total, "electricity_cost": cost,
            "cost_per_tb": cost / (saved_total / 1e12) if saved_total else None,
            "currency": core.load_config()["power"].get("currency", "$")}
