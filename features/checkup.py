"""Library check-up (1.69.0): will the drives fill up, do the videos still play, and is anything there twice?

It only reads videos, and never deletes or changes one. Three parts, on the Check-up tab:
  drives      free space per drive, written down once a day, so it can say when a drive will be full
  videos      a light test of each video: three short pieces (start, middle, end) are played into nothing.
              Only a video that looks wrong there is played in full, to be sure. One at a time, at the lowest
              priority, in the dashboard; each result is kept until the file changes
  duplicates  the same movie or episode in more than one file
Videos macenc gave up on that turn out to play fine can be sent back to the queue from there.
"""
import collections, os, re, subprocess, sys, threading, time

from macenc_features import Feature

PIECE = 6                    # seconds played at the start, the middle and the end
FULL_TIMEOUT = 3600          # the longest a full play-through may take
LIST_EVERY = 900             # seconds before the library is listed again
FORECAST_DAYS = 7            # days of free-space notes needed before guessing when a drive is full
PROBLEMS = {"broken": "Doesn't open", "short": "Cut short", "glitch": "Has glitches"}
GAVE_UP = re.compile(r"ffmpeg failed|duration mismatch|probe failed", re.I)
# ffmpeg's empty output complaining about uneven frame times: nothing is wrong with the video
HARMLESS = re.compile(r"non monotonically increasing dts|^\s*Last message repeated", re.I)
EXTRAS = re.compile(r"/(extras?|featurettes?|trailers?|behind the scenes|deleted scenes|interviews|samples?|shorts|other)/|[-. ](trailer|sample|featurette)\.\w+$", re.I)
EDITION = re.compile(r"\b(extended|director'?s cut|unrated|uncut|theatrical|remastered|final cut|imax|3d|cd ?\d|dis[ck] ?\d|part ?\d|pt ?\d)\b", re.I)
EPISODE = re.compile(r"\bS(\d{1,4})((?:[-. ]?E\d{1,4})+)\b", re.I)
YEAR = re.compile(r"\((\d{4})\)")

_lock = threading.Lock()
_work = {"thread": None, "file": "", "seconds": collections.deque(maxlen=50)}
_files = {"at": 0, "folders": None, "items": []}


# --------------------------------------------------------------- records ---
def db():
    import macenc_core as core
    con = core.db()
    con.executescript("""
        CREATE TABLE IF NOT EXISTS checkup (path TEXT PRIMARY KEY, size INTEGER, mtime REAL, state TEXT, detail TEXT, checked REAL);
        CREATE TABLE IF NOT EXISTS checkup_space (day TEXT, drive TEXT, free INTEGER, PRIMARY KEY (day, drive));
        CREATE TABLE IF NOT EXISTS checkup_keep (name TEXT PRIMARY KEY);""")
    return con


def remembered(key, default=None):
    import macenc_core as core
    with db() as con:
        return core.meta_get(con, "checkup_" + key, default)


def remember(key, value):
    import macenc_core as core
    with db() as con:
        core.meta_set(con, "checkup_" + key, value)


def is_on():
    return remembered("on") == "1"


def library(fresh=False):
    """[(path, size, mtime, inode)] of every video in the movie and TV folders whose drive is there."""
    import macenc_core as core
    with _lock:
        folders = core.watch_folders()
        if fresh or _files["folders"] != folders or time.time() - _files["at"] > LIST_EVERY:
            items = []
            for path in dict.fromkeys(core.video_files([f for f in folders if not core.is_offline(f)], music=False)):
                try:
                    info = os.stat(path)
                except OSError:
                    continue
                items.append((path, info.st_size, info.st_mtime, (info.st_dev, info.st_ino)))
            _files.update(at=time.time(), folders=folders, items=items)
        return _files["items"]


def results():
    """{path: {state, detail, checked}} of the videos checked since they last changed."""
    with db() as con:
        rows = {row[0]: row for row in con.execute("SELECT path, size, mtime, state, detail, checked FROM checkup")}
    found = {}
    for path, size, mtime, _ in library():
        row = rows.get(path)
        if row and row[1] == size and abs(row[2] - mtime) < 1:
            found[path] = {"state": row[3], "detail": row[4], "checked": row[5]}
    return found


def given_up():
    """{path: reason} of videos macenc failed to encode and then left alone."""
    import macenc_core as core
    done, queued = core.read_done(), {item["file"] for item in core.queue_items()}
    return {path: reason for path, reason in core.read_skipped().items()
            if GAVE_UP.search(reason) and path not in done and path not in queued}


# ---------------------------------------------------------------- videos ---
def play(path, start=None, seconds=None, timeout=300):
    """Play (part of) a video into nothing. Returns (seconds of picture that came out, error lines)."""
    command = ["nice", "-n", "19", "ffmpeg", "-v", "error", "-nostdin", "-threads", "2"]
    if os.path.exists("/usr/bin/ionice"):
        command[:0] = ["ionice", "-c", "3"]
    command += (["-ss", f"{start:.2f}"] if start else []) + ["-i", path] + (["-t", str(seconds)] if seconds else [])
    command += ["-map", "0:V:0", "-map", "0:a:0?", "-f", "null", "-progress", "pipe:1", "-"]
    result = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=timeout, stdin=subprocess.DEVNULL)
    frames = re.findall(r"^frame=\s*(\d+)", result.stdout, re.M)
    times = re.findall(r"^out_time_us=(\d+)", result.stdout, re.M)
    played = int(times[-1]) / 1e6 if times and frames and int(frames[-1]) else 0
    return played, [line for line in result.stderr.splitlines() if line.strip() and not HARMLESS.search(line)]


def minutes(seconds):
    return f"{int(seconds // 60)}:{int(seconds % 60):02d}"


def check_video(path):
    """(state, detail): ok, broken, short, glitch, or unsure when it couldn't be tested."""
    import macenc_core as core
    length = core.video_length(path)
    if not length:
        return "broken", "No playable video was found in this file."
    try:
        # many good videos end a little before their stated length: look for the end just before that
        slack = max(15, length * 0.02)
        starts = [0] if length < slack + PIECE * 3 else [0, length / 2, length - slack - PIECE]
        pieces = [play(path, start, PIECE) for start in starts]
        if all(played > 0 and not errors for played, errors in pieces):
            return "ok", ""
        # jumping into the middle can give harmless errors: play it all before saying anything is wrong
        played, errors = play(path, timeout=FULL_TIMEOUT)
    except subprocess.TimeoutExpired:
        return "unsure", "Testing it took too long."
    except OSError as error:
        return "unsure", f"It couldn't be tested ({error.strerror or error})."
    if not played:
        return "broken", "It opens, but no picture comes out."
    if played < length - slack:
        return "short", f"It stops after {minutes(played)} of {minutes(length)}."
    if errors:
        return "glitch", f"It plays to the end, with {len(errors)} error{'s' if len(errors) > 1 else ''} on the way. You may see short flickers or hear clicks."
    return "ok", ""


def save_result(path, state, detail):
    """Keep a result, unless the file changed while it was being tested."""
    info = os.stat(path)
    with db() as con:
        con.execute("INSERT OR REPLACE INTO checkup VALUES(?,?,?,?,?,?)", (path, info.st_size, info.st_mtime, state, detail, time.time()))


def next_video():
    """The next video without a result: first the ones macenc gave up on, then the newest."""
    known, gave_up = results(), given_up()
    todo = [item for item in library() if item[0] not in known]
    return max(todo, key=lambda item: (item[0] in gave_up, item[2]))[0] if todo else None


def work():
    """The background thread: one video after another until none is left or someone presses Pause."""
    known_bad = {path for path, found in results().items() if found["state"] in PROBLEMS}
    try:
        library(fresh=True)
        while is_on():
            path = next_video()
            if not path:
                break
            _work["file"], started = path, time.time()
            try:
                before = os.stat(path)
                state, detail = check_video(path)
                after = os.stat(path)
                if (before.st_size, before.st_mtime) == (after.st_size, after.st_mtime):
                    save_result(path, state, detail)
            except OSError:                             # moved or replaced meanwhile
                library(fresh=True)
            _work["seconds"].append(time.time() - started)
    finally:
        _work["file"] = ""
    bad = {path for path, found in results().items() if found["state"] in PROBLEMS}
    if bad - known_bad and not next_video():
        count = len(bad - known_bad)
        bell("checkup", "warn", f"Check-up: {count} video{'s' if count > 1 else ''} may be damaged", "See the Check-up tab.")


def bell(kind, level, title, text):
    import macenc_core as core
    events = sys.modules.get("macenc_feature_events")
    if events:
        events.add_events([events.event(kind, "problems", level, title, text)], core.load_config())


# ---------------------------------------------------------------- drives ---
def mount_of(folder):
    while not os.path.ismount(folder):
        folder = os.path.dirname(folder)
    return folder


def drives():
    """Every drive with a watch folder: free space, and the days until it's full once there are enough notes."""
    import macenc_core as core
    found = {}
    for folder in core.watch_folders(None, ("movies", "tv", "music")):
        if core.is_offline(folder):
            continue
        space, drive = os.statvfs(folder), mount_of(folder)
        found.setdefault(drive, {"drive": drive, "free": space.f_bavail * space.f_frsize, "total": space.f_blocks * space.f_frsize})
    with db() as con:
        for item in found.values():
            first = con.execute("SELECT day, free FROM checkup_space WHERE drive=? AND day>=? ORDER BY day LIMIT 1",
                                (item["drive"], day_text(time.time() - 30 * 86400))).fetchone()
            days = (time.time() - time.mktime(time.strptime(first[0], "%Y-%m-%d"))) / 86400 if first else 0
            used_per_day = (first[1] - item["free"]) / days if days >= FORECAST_DAYS else None
            item["notes_days"] = int(days)
            item["per_day"] = used_per_day
            item["days_left"] = item["free"] / used_per_day if used_per_day and used_per_day > 0 else None
            share, left = item["free"] / max(1, item["total"]), item["days_left"]
            item["state"] = ("bad" if share < 0.03 or (left is not None and left < 14) else
                             "warn" if share < 0.08 or (left is not None and left < 60) else "ok")
    return sorted(found.values(), key=lambda item: item["free"] / max(1, item["total"]))


def day_text(at):
    return time.strftime("%Y-%m-%d", time.localtime(at))


def note_space():
    """Once a day: write down the free space, and say it in the bell when a drive gets (nearly) full."""
    today = day_text(time.time())
    if remembered("space_day") == today:
        return
    found = drives()
    with db() as con:
        for item in found:
            con.execute("INSERT OR IGNORE INTO checkup_space VALUES(?,?,?)", (today, item["drive"], item["free"]))
        con.execute("DELETE FROM checkup_space WHERE day<?", (day_text(time.time() - 400 * 86400),))
    for item in found:
        before = remembered("told " + item["drive"], "ok")
        if item["state"] != before:
            remember("told " + item["drive"], item["state"])
            if item["state"] == "bad" or before == "ok":
                left = f"about {max(1, round(item['days_left']))} days until it's full" if item["days_left"] is not None else "nearly full"
                bell("drive", "bad" if item["state"] == "bad" else "warn", f"{item['drive']} is filling up",
                     f"{item['free'] / 1e9:,.0f} GB free, {left}.")
    remember("space_day", today)


# ------------------------------------------------------------ duplicates ---
def simple_name(text):
    return re.sub(r"[^\w]+", " ", re.sub(r"\{[^}]*\}|\[[^\]]*\]|\(\d{4}\)", " ", text).replace("&", " and ").replace("'", "").replace("’", "")).strip().lower()


def title_of(path, kind):
    """(name, year or "", what exactly) that is the same for two copies of one movie or episode; None: can't tell."""
    folder, file_name = os.path.split(path)
    parent = os.path.basename(folder)
    if kind == "tv":
        episode = EPISODE.search(file_name)
        if not episode:
            return None
        if re.match(r"(season|series|specials?)\b|s\d+$", parent, re.I):
            parent = os.path.basename(os.path.dirname(folder))
        numbers = ",".join(str(int(number)) for number in re.findall(r"E(\d+)", episode.group(2), re.I))
        # "E01-02" and "E01-E02" name the same double episode; "E01-02" alone must not pass for E01
        more = re.match(r"-(\d{1,3})\b", file_name[episode.end():])
        name, detail = parent, f"S{int(episode.group(1))}E{numbers}" + (f",{int(more.group(1))}" if more else "")
    else:
        name = parent if YEAR.search(parent) else file_name
        if not YEAR.search(name):
            return None
        name = name[:YEAR.search(name).end()]
        editions = {re.sub(r"\W", "", word.lower()) for word in EDITION.findall(re.sub(re.escape(name), "", file_name))}
        detail = " ".join(sorted(editions))
    year = YEAR.search(name)
    return simple_name(name), year.group(1) if year else "", detail


def duplicates():
    """[{name, title, files: [{path, size}], extra}]: the same thing in more than one file. extra: what the smaller copies use."""
    import macenc_core as core
    with db() as con:
        kept = {row[0] for row in con.execute("SELECT name FROM checkup_keep")}
    cfg = core.load_config()
    groups, years = collections.defaultdict(dict), collections.defaultdict(set)
    for path, size, _, inode in library():
        kind = "tv" if any(path.startswith(f + "/") for f in core.watch_folders(cfg, ("tv",))) else "movie"
        title = None if EXTRAS.search(path) else title_of(path, kind)
        if title and title[0]:
            name, year, detail = title
            groups[(kind, name, detail, year)].setdefault(inode, {"path": path, "size": size})   # (a hard link takes no extra space)
            if year:
                years[(kind, name)].add(year)
    merged = collections.defaultdict(dict)
    for (kind, name, detail, year), files in groups.items():
        known = years[(kind, name)]
        # "Show" is "Show (1999)" when that's the only one; with two of them, it could be either
        merged[(kind, name, detail, year or (next(iter(known)) if len(known) == 1 else ""))].update(files)
    found = []
    for key, files in merged.items():
        files = sorted(files.values(), key=lambda item: -item["size"])
        name = "|".join(key) + "|" + str(len(files))
        if len(files) > 1 and name not in kept:
            found.append({"name": name, "kind": key[0], "files": files, "extra": sum(item["size"] for item in files[1:])})
    return sorted(found, key=lambda item: -item["extra"])


# ------------------------------------------------------------------- job ---
def tick():
    """Job, every minute: the daily free-space note, and the checking thread while the check is on."""
    import macenc_core as core
    if "" in core.read_skipped():                      # lines without a file, from before 1.43 (music's first day)
        core._rename_in_tsv(core.SKIPPED, 0, {"": None})
    note_space()
    start_work()


def start_work():
    with _lock:
        thread = _work["thread"]
        if (thread and thread.is_alive()) or not is_on():
            return
        _work["thread"] = threading.Thread(target=work, name="checkup", daemon=True)
        _work["thread"].start()


# ------------------------------------------------------------------- web ---
def api_checkup(query):
    """GET /api/checkup → everything the Check-up tab shows."""
    videos, known, gave_up = library(), results(), given_up()
    sizes = {path: size for path, size, _, _ in videos}
    problems = [{"path": path, "label": PROBLEMS[found["state"]], **found} for path, found in known.items() if found["state"] in PROBLEMS]
    retry = [{"path": path, "size": sizes[path], "reason": reason} for path, reason in gave_up.items()
             if path in sizes and known.get(path, {}).get("state") == "ok"]
    left, seconds = len(videos) - len(known), _work["seconds"]
    double = duplicates()
    return {"on": is_on(), "file": _work["file"], "total": len(videos), "checked": len(known),
            "seconds_left": left * sum(seconds) / len(seconds) if seconds and left else None,
            "problems": sorted(problems, key=lambda item: (list(PROBLEMS).index(item["state"]), item["path"])),
            "unsure": sum(found["state"] == "unsure" for found in known.values()),
            "retry": sorted(retry, key=lambda item: item["path"]),
            "gave_up_left": sum(path in sizes and path not in known for path in gave_up),
            "drives": drives(), "forecast_days": FORECAST_DAYS,
            "duplicates": double[:200], "duplicates_total": len(double), "duplicates_bytes": sum(item["extra"] for item in double)}


def api_run(body):
    """POST /api/checkup/run {on} → start, carry on or pause checking the videos."""
    turn_on = bool(body.get("on"))
    remember("on", "1" if turn_on else "0")
    if turn_on:
        start_work()
    return {"message": "Checking your videos in the background." if turn_on else "Paused after the video it's on."}


def api_recheck(body):
    """POST /api/checkup/recheck {path} → forget a result, so the video is tested again."""
    with db() as con:
        con.execute("DELETE FROM checkup WHERE path=?", (body.get("path") or "",))
    return api_run({"on": True})


def api_retry(body):
    """POST /api/checkup/retry {path} (or nothing: all) → queue videos macenc gave up on that do play fine."""
    import macenc_core as core
    ready = [item["path"] for item in api_checkup({})["retry"]]
    chosen = [path for path in ready if not body.get("path") or path == body["path"]]
    if not chosen:
        raise ValueError("That video isn't on the list any more.")
    core._rename_in_tsv(core.SKIPPED, 0, {path: None for path in chosen})
    with core.db() as con:
        for path in chosen:
            con.execute("DELETE FROM attempts WHERE path=?", (path,))
            core.add_to_queue(con, path, "checkup")
    core.audit("checkup retry", f"{len(chosen)} file(s)")
    return {"message": f"Queued again: {os.path.basename(chosen[0])}" if len(chosen) == 1 else f"{len(chosen)} videos queued again."}


def api_keep(body):
    """POST /api/checkup/keep {name} → "Keep both": don't list these copies again."""
    with db() as con:
        con.execute("INSERT OR IGNORE INTO checkup_keep VALUES(?)", (str(body.get("name") or "")[:500],))
    return {"message": "Both are kept. They won't be listed again."}


FEATURE = Feature(
    name="checkup", title="Library check-up",
    description="When drives fill up, videos that no longer play, and movies or episodes you have twice. It only reads your videos.",
    get={"/api/checkup": api_checkup},
    post={"/api/checkup/run": api_run, "/api/checkup/recheck": api_recheck, "/api/checkup/retry": api_retry, "/api/checkup/keep": api_keep},
    tab={"label": "Check-up", "after": "stats"},
    jobs=[{"name": "tick", "every": 60, "run": tick}],
)
