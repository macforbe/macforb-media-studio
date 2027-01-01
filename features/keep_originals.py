"""Safety net for originals (1.32.0): keep each replaced original for a while, so an encode can be undone.

Off by default (Settings → Encoding → Keep originals). When it's on, encode.sh asks this feature (hook
"keep_original") just before it would delete an original. The original is then MOVED, not copied, into a
hidden folder ".macenc-originals" on the SAME drive (so no temp drive is needed and the move is instant):
the highest folder on that drive that macenc may write to. Plex, Radarr/Sonarr and macenc's own scan
skip hidden folders, and a ".plexignore" in it makes sure of it for Plex.

Kept originals are deleted again:
  - after "days" days
  - when the drive gets below "keep free" GB (oldest first), or the kept originals on one drive pass "at most" GB
If there isn't room on the drive for the original and the encode together, the original is deleted as before.

On the movie's or show's page: "Restore original" puts it back (the encode is deleted and macenc won't
encode it again), "Encode again from original" puts it back and queues it (e.g. after choosing Best quality).

The list is DATA/kept-originals.json: [{"id", "held", "original", "final", "size", "new_size", "at"}].
"""
import fcntl, json, os, shutil, subprocess, time, uuid

from macenc_features import Feature

HOLD_NAME = ".macenc-originals"


def store_file():
    import macenc_core as core
    return core.DATA / "kept-originals.json"


class Locked:
    """with Locked() as entries: read the list, change it in place; it's written back when the block ends.
    A lock file keeps the encoders and the dashboard from writing at the same time."""
    def __enter__(self):
        path = store_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = open(str(path) + ".lock", "w")
        fcntl.flock(self.lock, fcntl.LOCK_EX)
        try:
            self.entries = json.loads(path.read_text())
        except (OSError, ValueError):
            self.entries = []
        return self.entries

    def __exit__(self, error_type, error, trace):
        if error_type is None:
            path = store_file()
            temp_path = path.with_suffix(".tmp")
            temp_path.write_text(json.dumps(self.entries, indent=1))
            temp_path.replace(path)
        self.lock.close()


def read_entries():
    try:
        return json.loads(store_file().read_text())
    except (OSError, ValueError):
        return []


def hold_root(path, cfg=None):
    """Where kept originals of `path` go: the highest folder on the same drive that we may write to (so the
    move is instant), but not above the watch folder the file is in, and never a shared folder like /tmp."""
    import macenc_core as core, stat
    folders = [folder.rstrip("/") for folder in core.watch_folders(cfg or core.load_config())]
    folder = os.path.dirname(path)
    device = os.stat(folder).st_dev
    best = None
    while True:
        mode = os.stat(folder).st_mode
        shared = mode & stat.S_ISVTX and mode & stat.S_IWOTH              # like /tmp: anyone may write there
        if os.access(folder, os.W_OK | os.X_OK) and not shared:
            best = folder
        if folder in folders:
            return best                                                   # the top of its watch folder
        parent = os.path.dirname(folder)
        if parent == folder or os.stat(parent).st_dev != device:
            return best
        folder = parent


def free_bytes(folder):
    stats = os.statvfs(folder)
    return stats.f_bavail * stats.f_frsize


def delete_entry(entry, why):
    import macenc_core as core
    try:
        os.remove(entry["held"])
    except FileNotFoundError:
        pass
    core.log_line(f"Kept original deleted ({why}): {os.path.basename(entry['original'])}")


def make_room(entries, root, needed_bytes, settings, adding_bytes=0):
    """Delete the oldest kept originals on this drive until there's room. Returns the kept entries."""
    import macenc_core as core
    device = os.stat(root).st_dev
    on_trial = core.trial_files()                  # can still be undone: never deleted to make room
    keep_free = float(settings.get("keep_free_gb", 100)) * 1e9
    at_most = float(settings.get("max_gb", 1000)) * 1e9
    on_drive = sorted((entry for entry in entries if entry.get("device") == device
                       and entry["original"] not in on_trial), key=lambda entry: entry["at"])
    removed = set()
    for entry in on_drive:
        held_total = sum(other["size"] for other in on_drive if other["id"] not in removed)
        if free_bytes(root) - needed_bytes >= keep_free and held_total + adding_bytes <= at_most:
            break
        delete_entry(entry, "making room on the drive")
        removed.add(entry["id"])
    return [entry for entry in entries if entry["id"] not in removed]


def keep_original(source, final, new_size, cfg):
    """Hook, called by encode.sh (through `macenc_core.py keep-original`) instead of deleting the original.
    Moves it away and returns where it went, or returns None (encode.sh then deletes it as before)."""
    import macenc_core as core
    settings = cfg["keep_originals"]
    on_trial = source in core.trial_files()        # "Try it first" promises an undo, also with this setting off
    if not (settings.get("enabled") or on_trial) or not os.path.isfile(source):
        return None
    root = hold_root(source, cfg)
    if not root:
        core.log_line(f"Original not kept (no folder macenc may write to on its drive): {source}")
        return None
    size = os.path.getsize(source)
    new_size = int(new_size or 0)
    with Locked() as entries:
        if not on_trial:                          # (a trial checked for room before it started)
            entries[:] = make_room(entries, root, new_size, settings, adding_bytes=size)
        if not on_trial and free_bytes(root) - new_size < float(settings.get("keep_free_gb", 100)) * 1e9:
            core.log_line(f"Original not kept (its drive is low on space): {source}")
            return None
        hold_folder = os.path.join(root, HOLD_NAME, time.strftime("%Y-%m-%d"))
        os.makedirs(hold_folder, exist_ok=True)
        ignore_file = os.path.join(root, HOLD_NAME, ".plexignore")
        if not os.path.exists(ignore_file):
            with open(ignore_file, "w") as handle:
                handle.write("# macenc keeps replaced originals here for a while; Plex should not list them\n*\n")
        entry_id = uuid.uuid4().hex[:10]
        held = os.path.join(hold_folder, f"{entry_id}-{os.path.basename(source)}")
        os.rename(source, held)                    # same drive: instant, no copy
        entries.append({"id": entry_id, "held": held, "original": source, "final": final, "size": size,
                        "new_size": new_size, "at": time.time(), "device": os.stat(root).st_dev})
    days = int(settings.get("days", 14))
    core.log_line(f"Original kept for {days} days: {os.path.basename(source)}")
    return held


def cleanup():
    """Job (every 30 min): delete kept originals that are older than "days", or whose file is gone."""
    import macenc_core as core
    cfg = core.load_config()
    settings = cfg["keep_originals"]
    limit = time.time() - int(settings.get("days", 14)) * 86400
    on_trial = core.trial_files()
    with Locked() as entries:
        kept = []
        for entry in entries:
            if not os.path.exists(entry["held"]):
                continue                                         # deleted by hand: forget it
            if entry["at"] < limit and entry["original"] not in on_trial:
                delete_entry(entry, f"older than {settings.get('days', 14)} days")
                continue
            kept.append(entry)
        roots = {os.path.dirname(os.path.dirname(os.path.dirname(entry["held"]))) for entry in kept}
        for root in roots:
            if os.path.isdir(root):
                kept = make_room(kept, root, 0, settings)
        entries[:] = kept


def entries_for(paths):
    """Kept originals whose encode is one of these paths (a movie's file, a show's episodes)."""
    wanted = set(paths)
    return [entry for entry in read_entries() if entry["final"] in wanted and os.path.exists(entry["held"])]


def public_entry(entry, cfg):
    days = int(cfg["keep_originals"].get("days", 14))
    return {"id": entry["id"], "file": os.path.basename(entry["original"]), "final": entry["final"],
            "size": entry["size"], "new_size": entry["new_size"], "kept_at": entry["at"],
            "until": entry["at"] + days * 86400}


def api_list(query):
    """GET /api/originals?path=…(&path=…) → kept originals for these files; without path: all of them."""
    import macenc_core as core
    cfg = core.load_config()
    paths = query.get("path") or []
    entries = entries_for(paths) if paths else [entry for entry in read_entries() if os.path.exists(entry["held"])]
    return {"enabled": bool(cfg["keep_originals"].get("enabled")), "items": [public_entry(entry, cfg) for entry in entries],
            "total_bytes": sum(entry["size"] for entry in entries)}


def remove_from_done(path):
    """Take a file out of done.tsv (it isn't our encode any more), so the scan doesn't queue it as 'changed'."""
    import macenc_core as core
    lines = core.DONE.read_text(errors="replace").splitlines() if core.DONE.exists() else []
    kept = [line for line in lines if line.split("\t")[0] != path]
    if len(kept) != len(lines):
        temp_path = core.DONE.with_suffix(".tmp")
        temp_path.write_text("\n".join(kept) + ("\n" if kept else ""))
        temp_path.replace(core.DONE)


def restored_file():
    import macenc_core as core
    return core.DATA / "restored-originals.json"


_restored_cache = {"mtime": None, "paths": set()}


def restored_paths():
    """Files whose original was restored (cached until the file changes: the backlog asks for every file)."""
    try:
        mtime = restored_file().stat().st_mtime
    except OSError:
        return set()
    if mtime != _restored_cache["mtime"]:
        try:
            _restored_cache.update(paths=set(json.loads(restored_file().read_text())), mtime=mtime)
        except (OSError, ValueError):
            return set()
    return set(_restored_cache["paths"])


def exclude(path, cfg):
    """Hook: a restored original is never encoded again by itself."""
    return "original restored on its page" if path in restored_paths() else None


def restore(body):
    """POST /api/originals/restore {"id", "again": bool} → put the original back in place of its encode."""
    return put_back(str(body.get("id") or ""), again=bool(body.get("again")))


def put_back(entry_id, again=False, may_encode=False):
    """Put one original back. again: and queue it to encode once more. may_encode: leave it in the backlog
    (features/simple.py undoing a trial); otherwise a restored file is never encoded again by itself."""
    import macenc_core as core
    with Locked() as entries:
        entry = next((entry for entry in entries if entry["id"] == entry_id), None)
        if not entry or not os.path.exists(entry["held"]):
            raise ValueError("That original isn't kept any more.")
        claimed = core.claimed_paths()
        if entry["final"] in claimed or entry["original"] in claimed:
            raise ValueError("A GPU is working on this file right now. Try again when it's done.")
        os.replace(entry["held"], entry["original"])               # back in place (replaces the encode if same name)
        if entry["final"] != entry["original"] and os.path.exists(entry["final"]):
            os.remove(entry["final"])                             # the encode had another name (.mp4 → .mkv)
        entries[:] = [other for other in entries if other["id"] != entry_id]
    remove_from_done(entry["final"])
    restored = restored_paths()
    if again:
        restored.discard(entry["original"])
        with core.db() as con:
            core.add_to_queue(con, entry["original"], "you")
            con.execute("UPDATE queue SET priority=1 WHERE path=?", (entry["original"],))
    elif may_encode:
        restored.discard(entry["original"])
    else:
        restored.add(entry["original"])
    restored_file().write_text(json.dumps(sorted(restored)))
    name = os.path.basename(entry["original"])
    core.log_line(f"Original restored{' and queued to encode again' if again else ''}: {name}")
    # let Radarr/Sonarr and Plex see the file change (the same helpers encode.sh uses)
    for helper in (["arr_notify.py", entry["original"]], ["macenc_core.py", "plex-refresh", entry["original"]]):
        try:
            output = subprocess.run(["python3", "-I", str(core.APP / helper[0]), *helper[1:]], capture_output=True,
                                    text=True, timeout=60).stdout
            for line in output.splitlines():
                core.log_line(line)
        except (OSError, subprocess.SubprocessError):
            pass
    return {"message": f"{name} is back{' and first in the queue' if again else ''}."}


def new_install(cfg):
    """Hook: a brand-new install starts with the safety net on (1.66.0), so a first try can be undone."""
    cfg["keep_originals"]["enabled"] = True


def validate(section, cfg):
    if section.get("enabled") and int(section.get("keep_free_gb", 100)) < 20:
        raise ValueError("Keep originals: keep at least 20 GB free on each drive.")


FEATURE = Feature(
    name="keep_originals", title="Keep originals",
    description=("A safety net: instead of deleting the original after an encode, macenc moves it into a hidden folder "
                 "on the same drive (no extra drive needed) and keeps it for a while. On the movie's or show's page you "
                 "can then put it back, or encode it again from the original. Uses space: each kept original takes "
                 "what it took before, until it's deleted."),
    settings="keep_originals",
    defaults={"enabled": False, "days": 14, "keep_free_gb": 100, "max_gb": 1000},
    fields=[
        {"key": "enabled", "type": "bool", "switch": True, "label": "Keep originals",
         "on": "On: after each encode the original is moved to a hidden folder on the same drive and kept, so you can undo it.",
         "off": "Off: the original is deleted as soon as its encode is checked (the normal way)."},
        {"key": "days", "type": "int", "label": "Keep them for (days)", "min": 1, "max": 365},
        {"key": "keep_free_gb", "type": "int", "label": "Always keep this much free on each drive (GB)", "min": 20, "max": 100000,
         "help": "When a drive gets fuller, the oldest kept originals on it are deleted first. If there's no room at all, "
                 "the original is deleted right away, as without this setting."},
        {"key": "max_gb", "type": "int", "label": "At most this much kept per drive (GB)", "min": 1, "max": 100000},
    ],
    settings_page="encoding", validate=validate,
    get={"/api/originals": api_list}, post={"/api/originals/restore": restore},
    jobs=[{"name": "cleanup", "every": 1800, "run": cleanup}],
    hooks={"keep_original": keep_original, "exclude": exclude, "new_install": new_install},
)
