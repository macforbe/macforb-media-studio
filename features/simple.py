"""Simple view (1.66.0): one friendly page instead of the whole dashboard, and "Try it first".

The Simple view shows what macenc is doing, the space saved and one picture choice. Nothing is
lost: "Advanced" in the top bar brings the full dashboard back. New installs start in the Simple view;
existing ones keep the full dashboard until someone switches.

Try it first: encode three small files, look at the before/after pictures, then say "Looks good" or "Undo".
Until then macenc_core.pick() offers the GPUs nothing else, and the originals of those files are always kept
(features/keep_originals.py), whatever the settings say. See macenc_core.trial().
"""
import json, os, sys, threading, time

from macenc_features import Feature

TRY_FILES = 3
SPARE_BYTES = 5e9            # free space wanted on a drive on top of the trial's files
_lock = threading.Lock()     # two clicks at once must not start or answer a trial twice


def _keep_originals():
    """The Keep originals feature's module (features/keep_originals.py)."""
    import macenc_features
    macenc_features.all_features()
    return sys.modules["macenc_feature_keep_originals"]


def _kept_entries():
    try:
        return [entry for entry in _keep_originals().read_entries() if os.path.exists(entry["held"])]
    except KeyError:
        return []                            # that feature didn't load


def _write_trial(state, files, started=None):
    import macenc_core as core
    temp_file = core.TRIAL_FILE.with_suffix(".tmp")
    temp_file.write_text(json.dumps({"state": state, "files": files, "started": started or time.time()}))
    temp_file.replace(core.TRIAL_FILE)


def _title_folder(path, folders):
    """The movie's or show's own folder: the trial takes different titles, not three episodes of one show."""
    for folder in folders:
        if path.startswith(folder + "/"):
            return os.path.dirname(path) if os.path.dirname(path) != folder else path
    return path


def choose_files(items, folders, previous=()):
    """Up to TRY_FILES paths: the previous trial's first (to compare settings), then the smallest files of
    different titles, so a first try takes minutes instead of hours."""
    import macenc_core as core
    free = [item for item in items if not item.get("claimed") and not core.MUSIC_EXT.search(item["path"])]
    chosen = [item for item in free if item["path"] in previous][:TRY_FILES]
    titles = {_title_folder(item["path"], folders) for item in chosen}
    rest = sorted((item for item in free if item not in chosen), key=lambda item: item["size"])
    for only_new_titles in (True, False):
        for item in rest:
            if len(chosen) >= TRY_FILES:
                break
            title = _title_folder(item["path"], folders)
            if item not in chosen and not (only_new_titles and title in titles):
                chosen.append(item)
                titles.add(title)
    return chosen


def start_trial(body):
    """POST /api/simple/try → start a trial. The page starts the GPUs itself (/api/worker)."""
    import macenc_core as core, macenc_features
    with _lock:
        current = core.trial()
        if current and current["state"] == "running":
            raise ValueError("You're already trying some files.")
        cfg = core.load_config()
        items = choose_files(core.backlog(cfg), core.watch_folders(cfg), set(current["files"]) if current else ())
        if not items:
            raise ValueError("There's nothing to try yet. Look for files to shrink first.")
        if "keep_originals" not in macenc_features.all_features():
            raise ValueError("Trying needs the Keep originals feature, which didn't load.")
        needed = {}
        for item in items:
            folder = os.path.dirname(item["path"])
            if not os.access(folder, os.W_OK):
                raise ValueError(f"macenc may not write in {folder}, so it can't shrink files there.")
            device = os.stat(folder).st_dev
            needed.setdefault(device, [folder, SPARE_BYTES])[1] += item["size"]
        for folder, room in needed.values():
            space = os.statvfs(folder)
            if space.f_bavail * space.f_frsize < room:
                raise ValueError(f"Trying safely needs {room / 1e9:.0f} GB free on the drive of {folder}, "
                                 "to keep the originals. Free up some space first.")
        _write_trial("running", [item["path"] for item in items])
    core.audit("try it first", "started")
    core.log_line(f"Try it first: {len(items)} file(s), everything else waits for your answer")
    return {"message": f"Trying {len(items)} file{'' if len(items) == 1 else 's'} first. Nothing else is touched."}


def trial_results(current):
    """What happened to each file of the trial, for the page."""
    import macenc_core as core
    done, skipped, claimed = core.read_done(), core.read_skipped(), core.claimed_paths()
    kept = {entry["original"] for entry in _kept_entries()}
    results = []
    for path in current["files"]:
        final = os.path.splitext(path)[0] + ".mkv"
        item = {"file": path, "final": final, "name": os.path.basename(path), "undo": path in kept}
        if path in claimed or final in claimed:
            item["status"] = "working"
        elif final in done:
            item.update(status="done", before=done[final][0], after=done[final][1])
        elif path in skipped:
            item.update(status="kept", reason=skipped[path])
        elif not os.path.exists(path):
            item.update(status="kept", reason="the file is gone")
        elif core.excluded(path, core.load_config()):
            item.update(status="kept", reason="set to never encode")
        else:
            item["status"] = "waiting"
        results.append(item)
    return results


def answer_trial(body):
    """POST /api/simple/answer {"good": true|false}. Good: carry on with the whole library.
    Not good: put the originals back, and encode nothing until the person decides."""
    import macenc_core as core
    good = body.get("good")
    if not isinstance(good, bool):
        raise ValueError("Say whether it looks good.")
    with _lock:
        current = core.trial()
        if not current:
            raise ValueError("There's nothing to answer: no try is going on.")
        if good:
            core.TRIAL_FILE.unlink(missing_ok=True)
            core.audit("try it first", "looks good")
            core.log_line("Try it first: looks good, going on with the library")
            return {"message": "Great. macenc now works through the rest of your library."}
        results = trial_results(current)
        if any(item["status"] == "working" for item in results):
            raise ValueError("One of the files is still being worked on. Try again when it's done.")
        # Held before the first file goes back, or a GPU could pick the restored file up again at once
        _write_trial("held", current["files"], current["started"])
        keep = _keep_originals()
        entries = {entry["original"]: entry["id"] for entry in keep.read_entries()}
        restored, problems = 0, []
        for item in results:
            if item["status"] != "done":
                continue
            try:
                keep.put_back(entries[item["file"]], may_encode=True)
                restored += 1
            except (KeyError, OSError, ValueError) as error:
                problems.append(f"{item['name']}: {'its original was not kept' if isinstance(error, KeyError) else error}")
    core.audit("try it first", "undone")
    if problems:
        return {"message": f"{restored} original(s) are back. Not put back: {'; '.join(problems)}", "problem": True}
    return {"message": "Your originals are back. Pick another picture setting, or try again."}


def picture_choice(cfg):
    """The preset in use, or "custom" when Advanced has its own numbers or other settings for TV."""
    choice, tv = cfg["encode"]["preset"], cfg.get("tv") or {}
    if not tv.get("same_as_movies", True) and (tv.get("encode") or {}).get("preset") != choice:
        return "custom"
    return choice


def save_picture(body):
    """POST /api/simple/picture {"choice": smaller|balanced|quality} → for movies and TV, from the next file on."""
    import macenc_core as core
    choice = body.get("choice")
    if choice not in core.ENCODE_PRESETS:
        raise ValueError("Pick one of the three picture choices.")
    cfg = core.load_config()
    cfg["encode"]["preset"] = choice
    if not cfg["tv"].get("same_as_movies", True):
        cfg["tv"]["encode"]["preset"] = choice
    core.save_config(cfg)
    core.audit("settings saved", "simple: picture choice")
    return {"message": "Saved. It's used from the next file on."}


def save_view(body):
    """POST /api/simple/view {"view": "simple"|"advanced"}"""
    import macenc_core as core
    view = body.get("view")
    if view not in ("simple", "advanced"):
        raise ValueError("Pick the simple or the advanced view.")
    cfg = core.load_config()
    cfg["simple"]["view"] = view
    core.save_config(cfg)
    return {"message": "Simple view on." if view == "simple" else "This is the full dashboard. “Simple view” in the top bar brings you back."}


def api_simple(query):
    """GET /api/simple → what the page needs on top of /api/status."""
    import macenc_core as core
    cfg, current = core.load_config(), core.trial()
    results = trial_results(current) if current else []
    state = None
    if current:
        finished = all(item["status"] in ("done", "kept") for item in results)
        state = "held" if current["state"] == "held" else "review" if finished else "running"
    kept = _kept_entries()
    with core.db() as con:
        scanned = bool(core.meta_get(con, "last_full_rescan"))
    return {"picture": picture_choice(cfg), "folders": bool(core.watch_folders(cfg)), "scanned": scanned,
            "trial": {"state": state, "files": results} if current else None,
            "keep": {"on": bool(cfg["keep_originals"]["enabled"]), "days": int(cfg["keep_originals"]["days"]),
                     "files": len(kept), "bytes": sum(entry["size"] for entry in kept),
                     "undo": {entry["final"]: entry["id"] for entry in kept}}}


def new_install(cfg):
    """Hook: a brand-new install opens in the Simple view."""
    cfg["simple"]["view"] = "simple"


FEATURE = Feature(
    name="simple", title="Simple view",
    description=("One friendly page with what macenc is doing, the space saved and one picture choice. "
                 "The full dashboard stays one click away."),
    settings="simple", defaults={"view": "advanced"},
    fields=[{"key": "view", "type": "select", "label": "The dashboard opens as",
             "options": [["simple", "Simple view"], ["advanced", "Full dashboard"]],
             "help": "You can also switch with the button in the top bar."}],
    settings_page="general",
    tab={"label": "Home", "after": "dash"},
    get={"/api/simple": api_simple},
    post={"/api/simple/try": start_trial, "/api/simple/answer": answer_trial,
          "/api/simple/picture": save_picture, "/api/simple/view": save_view},
    hooks={"new_install": new_install},
)
