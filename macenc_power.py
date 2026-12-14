#!/usr/bin/env python3
"""Electricity use and cost of the encoder.

The web dashboard samples each encoding GPU's power draw every 15 s (nvidia-smi
power.draw, plus the "extra watts" set for that machine) and calls record().
Each sample is priced with the time-of-day rates in config.json -> power.rates.
Encodes finished before logging started get an estimate from encode.log
(their encode time x that worker's average measured watts); those are marked
"estimated".
"""
import datetime as dt, os, re, time
import macenc_core as core

FALLBACK_GPU_WATTS = {}           # used before any watts were measured: 220 W
DAYS = ("all", "weekdays", "weekends")


def _mins(hhmm):
    hours, minutes = map(int, hhmm.split(":"))
    return hours * 60 + minutes


def validate_rates(rates):
    if not rates:
        raise ValueError("Add at least one price.")
    clean_rates = []
    for rate in rates:
        name = str(rate.get("name") or "").strip()[:40] or "Rate"
        try:
            price = float(rate.get("price"))
        except (TypeError, ValueError):
            raise ValueError(f"Price for '{name}' must be a number, e.g. 0.32")
        if not 0 <= price < 10:
            raise ValueError(f"Price for '{name}' looks wrong (per kWh, e.g. 0.32).")
        for k in ("start", "end"):
            if not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", str(rate.get(k) or "")):
                raise ValueError(f"'{name}': times must look like 16:00.")
        days = rate.get("days") or "all"
        if days not in DAYS:
            raise ValueError(f"'{name}': days must be all, weekdays or weekends.")
        clean_rates.append({"name": name, "price": round(price, 5), "start": rate["start"], "end": rate["end"], "days": days})
    return clean_rates


def price_at(ts, rates):
    """Price per kWh at a moment. The most specific matching period wins
    (weekday/weekend periods over 'all', shorter periods over longer ones)."""
    moment = dt.datetime.fromtimestamp(ts)
    minute, weekend = moment.hour * 60 + moment.minute, moment.weekday() >= 5
    best = None
    for rate in rates:
        if rate["days"] == "weekdays" and weekend or rate["days"] == "weekends" and not weekend:
            continue
        start, end = _mins(rate["start"]), _mins(rate["end"])
        length = (end - start) % 1440 or 1440
        if (minute - start) % 1440 < length:
            rank = (rate["days"] == "all", length)
            if best is None or rank < best[0]:
                best = (rank, rate["price"])
    return best[1] if best else (rates[0]["price"] if rates else 0)


def cost_between(t0, t1, watts, rates):
    """(kWh, cost) for running at `watts` from t0 to t1, priced minute by minute."""
    kwh = cost = 0.0
    moment = t0
    while moment < t1:
        step = min(60, t1 - moment)
        energy_kwh = watts * step / 3.6e6
        kwh += energy_kwh
        cost += energy_kwh * price_at(moment, rates)
        moment += step
    return kwh, cost


def db():
    con = core.db()
    con.executescript("""
        CREATE TABLE IF NOT EXISTS power_log (
            ts REAL NOT NULL, worker TEXT NOT NULL, file TEXT, watts REAL, kwh REAL, cost REAL,
            estimated INTEGER NOT NULL DEFAULT 0);
        CREATE INDEX IF NOT EXISTS power_log_ts ON power_log(ts);
        CREATE INDEX IF NOT EXISTS power_log_file ON power_log(file);
    """)
    return con


def record(worker, file, watts, seconds, cfg=None):
    cfg = cfg or core.load_config()
    now = time.time()
    kwh, cost = cost_between(now - seconds, now, watts, cfg["power"]["rates"])
    with db() as con:
        con.execute("INSERT INTO power_log(ts, worker, file, watts, kwh, cost) VALUES(?,?,?,?,?,?)",
                    (now, worker, file, watts, kwh, cost))


def average_watts(con, worker):
    row = con.execute("SELECT AVG(watts), COUNT(*) FROM power_log WHERE worker=? AND estimated=0", (worker,)).fetchone()
    return row[0] if row and row[1] >= 20 else None


def encode_runs():
    """(worker, file, start, end) for every finished encode in encode.log."""
    line_pattern = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) \[(\w+)\] (ENCODE \[[^\]]*\] (.*)|DONE .*)$")
    started, runs = {}, []
    try:
        lines = core.LOG.read_text(errors="replace").splitlines()
    except OSError:
        return runs
    for line in lines:
        match = line_pattern.match(line)
        if not match:
            continue
        timestamp = dt.datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S").timestamp()
        if match.group(4):
            started[match.group(2)] = (timestamp, match.group(4))
        elif match.group(2) in started:
            started_at, file = started.pop(match.group(2))
            runs.append((match.group(2), file, started_at, timestamp))
    return runs


def backfill_estimates(cfg=None):
    """Estimate energy for finished encodes that have no measured samples.
    Re-run after changing rates: estimates are recomputed, measured samples are re-priced."""
    cfg = cfg or core.load_config()
    rates, extra = cfg["power"]["rates"], cfg["power"]["extra_watts"]
    with db() as con:
        measured = {row[0] for row in con.execute("SELECT DISTINCT file FROM power_log WHERE estimated=0")}
        con.execute("DELETE FROM power_log WHERE estimated=1")
        count = 0
        for worker, file, started_at, finished_at in encode_runs():
            if file in measured:
                continue
            watts = (average_watts(con, worker) or FALLBACK_GPU_WATTS.get(worker, 220) + extra.get(worker, 50))
            kwh, cost = cost_between(started_at, finished_at, watts, rates)
            con.execute("INSERT INTO power_log(ts, worker, file, watts, kwh, cost, estimated) VALUES(?,?,?,?,?,?,1)",
                        (finished_at, worker, file, watts, kwh, cost))
            count += 1
    return count


def reprice(cfg=None):
    """Re-price every sample with the current rates (after the rates change)."""
    cfg = cfg or core.load_config()
    rates = cfg["power"]["rates"]
    with db() as con:
        rows = con.execute("SELECT rowid, ts, kwh FROM power_log WHERE estimated=0").fetchall()
        con.executemany("UPDATE power_log SET cost=? WHERE rowid=?",
                        [(kwh * price_at(timestamp - 7.5, rates), row_id) for row_id, timestamp, kwh in rows])
    backfill_estimates(cfg)


def summary(cfg=None):
    """Electricity totals for the Power page: today, this week, this month, all time, per file and per day."""
    cfg = cfg or core.load_config()
    now = dt.datetime.now()
    start_of_today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    start_of_week = start_of_today - dt.timedelta(days=start_of_today.weekday())
    start_of_month = start_of_today.replace(day=1)
    with db() as con:
        def totals_since(since=0):
            kwh, cost = con.execute("SELECT COALESCE(SUM(kwh),0), COALESCE(SUM(cost),0) FROM power_log WHERE ts>=?",
                                    (since,)).fetchone()
            return {"kwh": round(kwh, 3), "cost": round(cost, 2)}
        # all reads happen here, while the database connection is still open
        today = totals_since(start_of_today.timestamp())
        week = totals_since(start_of_week.timestamp())
        month = totals_since(start_of_month.timestamp())
        total = totals_since()
        per_file = con.execute("""SELECT file, worker, SUM(kwh), SUM(cost), MAX(estimated), MIN(ts), MAX(ts)
                                  FROM power_log GROUP BY file ORDER BY MAX(ts) DESC LIMIT 40""").fetchall()
        per_day = con.execute("""SELECT date(ts,'unixepoch','localtime') d, SUM(kwh), SUM(cost) FROM power_log
                                 WHERE ts>=? GROUP BY d ORDER BY d""",
                              ((start_of_today - dt.timedelta(days=13)).timestamp(),)).fetchall()
        average_by_worker = {worker: average_watts(con, worker) for worker in cfg["power"]["extra_watts"]}
        estimated_files = con.execute("SELECT COUNT(DISTINCT file) FROM power_log WHERE estimated=1").fetchone()[0]
        file_count = con.execute("SELECT COUNT(DISTINCT file) FROM power_log").fetchone()[0]
    return {
        "currency": cfg["power"]["currency"], "price_now": price_at(time.time(), cfg["power"]["rates"]),
        "today": today, "week": week, "month": month,
        "total": total, "per_movie_avg": round(total["cost"] / file_count, 2) if file_count else None,
        "estimated_files": estimated_files,
        "files": [{"name": os.path.basename(file or "?"), "worker": worker, "kwh": round(kwh, 3), "cost": round(cost, 3),
                   "estimated": bool(estimated), "finished": last_sample}
                  for file, worker, kwh, cost, estimated, first_sample, last_sample in per_file],
        "days": [{"day": day, "kwh": round(kwh, 3), "cost": round(cost, 2)} for day, kwh, cost in per_day],
        "avg_watts": {worker: round(watts) if watts else None for worker, watts in average_by_worker.items()},
    }
