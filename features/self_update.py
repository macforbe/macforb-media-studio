"""Updates (1.39.0): find out whether a newer macenc exists, say what is in it, and install it.

Everything here happens from the About page (see the Updates card). macenc's own folder is a git
checkout of the same repository the release tarballs come from, so:

  "check for updates"  fetches the repository (never changes any file) and compares the version this
                       copy is running with the newest version on the main branch
  "update now"         checks out the newest main and restarts the dashboard, which comes back on the
                       new version by itself
  "go back to ..."     the same, to an older release: the About page lists the last 20 versions and
                       you pick one (this is the downgrade option; the copy stays on git, so nothing
                       is lost by going back)
  "restart"            restarts the dashboard without changing any file

Updating only happens when you ask for it, unless the "update automatically" switch is on (off by
default, Settings → General → Updates). With it on, a check that finds a newer version installs it
after the current file finishes — never in the middle of one, because the dashboard restarts.

Where the updates come from depends on how macenc was installed. A git clone is updated with git, over
the address it was cloned from. An install unpacked from a release asks GitHub over plain HTTPS — no
account, no key — and is updated by downloading that release's tarball, checking it, and replacing the
program files. Either way the version you were on is kept, and if an update cannot start, macenc puts
it back by itself the next time it starts.
"""
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import macenc_core as core
from macenc_features import Feature

APP = core.APP                              # this copy's own folder, wherever it is installed
DEFAULT_REPOSITORY = "macforbe/macforb-media-studio"    # where updates are looked for unless told otherwise
UNIT = "macenc-web"                      # the dashboard service (install.sh writes it)
CHECK_EVERY = 6 * 3600                   # the background job's gap: six hours
LISTED_VERSIONS = 20                     # how many older releases the downgrade list offers
VERSION_IN_FILE = re.compile(r'^VERSION = "([0-9][0-9.]*)"', re.M)   # ^ means "start of a line" here

# What a check or an update last did. Kept in the database so a restart of the dashboard does not
# lose it, and so the background job and the buttons agree on what was seen.
MEMORY_KEY = "self_update"
# A tarball update is recorded here before it restarts the dashboard, and cleared once the new version
# has come up. If the dashboard dies instead, the record is still here and the next start undoes it.
PENDING = "pending-update.json"           # inside the data folder
STARTS_BEFORE_SURE = 3                    # a version that survives this many starts is accepted


# ----------------------------------------------------------------- git ----
def git(*args, timeout=120):
    """Run git inside this copy's own folder. Returns (ok, output); output is plain text.

    The environment of the dashboard is passed on. GIT_SSH_COMMAND is deliberately NOT set: on a
    machine where git is configured with host aliases (a deploy key per repository), setting it here
    would replace that configuration and the alias would stop resolving. Only the parts that could
    make git wait for a human are set.
    """
    environment = dict(os.environ)
    environment.update({"GIT_TERMINAL_PROMPT": "0",          # never ask for a password
                        "GIT_PAGER": "cat", "GIT_OPTIONAL_LOCKS": "0"})
    try:
        result = subprocess.run(["git", "-C", str(APP), *args], capture_output=True, text=True,
                                timeout=timeout, env=environment)
    except (OSError, subprocess.SubprocessError) as error:
        return False, str(error)
    return result.returncode == 0, (result.stdout + result.stderr).strip()


def is_git_checkout():
    return (APP / ".git").is_dir()


def current_version():
    """The version this copy is running (from the file on disk, not from a cached import)."""
    try:
        match = VERSION_IN_FILE.search((APP / "macenc_core.py").read_text(errors="replace"))
    except OSError:
        return None
    return match.group(1) if match else None


def version_parts(version):
    """("1", "39", "0") from "1.39.0"; missing parts count as 0, so odd versions still compare."""
    parts = []
    for piece in str(version or "0").split("."):
        digits = re.match(r"[0-9]+", piece.strip())
        parts.append(int(digits.group(0)) if digits else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3])


def newest_than(left, right):
    return version_parts(left) > version_parts(right)


def remote_versions(limit=LISTED_VERSIONS):
    """[(version, tag name)] of the newest releases on the remote, newest first. [] when it can't be read."""
    ok, output = git("ls-remote", "--tags", "origin", "refs/tags/v*")
    if not ok or not output:
        return []
    tags = []
    for line in output.splitlines():
        fields = line.split("\t")
        if len(fields) == 2 and fields[1].startswith("refs/tags/v"):
            tags.append(fields[1][len("refs/tags/v"):])
    tags = [tag for tag in tags if re.fullmatch(r"[0-9]+(\.[0-9]+)*", tag)]
    tags.sort(key=version_parts, reverse=True)
    return [(tag, f"v{tag}") for tag in tags[:limit]]


def remote_version():
    """The newest version the repository has, or None."""
    versions = remote_versions(1)
    return versions[0][0] if versions else None


def local_versions(limit=LISTED_VERSIONS):
    """[(version, tag)] this copy already has locally (its git history), newest first."""
    ok, output = git("tag", "--list", "v*")
    if not ok or not output:
        return []
    tags = sorted({line.strip()[1:] for line in output.splitlines() if line.strip().startswith("v")},
                  key=version_parts, reverse=True)
    return [(tag, f"v{tag}") for tag in tags[:limit]]


# ------------------------------------------------- the same thing over HTTPS ----
# A macenc that was unpacked from a release tarball has no .git folder, so it cannot ask git for
# anything. GitHub answers the same question over plain HTTPS — no account, no key, no token — so this
# is the fallback for those installs (and for a git checkout whose remote is unreachable).
API = "https://api.github.com/repos/{owner}/{repo}"
TAG_ARCHIVE = "https://github.com/{owner}/{repo}/archive/refs/tags/v{version}.tar.gz"
HTTP_TIMEOUT = 60


def repository(cfg=None):
    """"owner/repo" this copy looks for updates at: the setting, or this clone's own remote.

    Read from `git remote -v` when there is a clone, so a private fork keeps working; the setting
    (Settings → General → Updates) is what a tarball install uses, and what a fork can point elsewhere at.
    """
    settings = (cfg or core.load_config()).get("self_update") or {}
    typed = str(settings.get("repository") or "").strip().strip("/")
    if typed:
        typed = re.sub(r"^https?://github\.com/", "", typed).removeprefix("github.com/")
        if re.fullmatch(r"[\w.-]+/[\w.-]+", typed):
            return typed
    ok, output = git("remote", "get-url", "origin")
    if ok and output:
        match = re.search(r"github\.com[:/]+([\w.-]+/[\w.-]+?)(?:\.git)?\s*$", output.strip())
        if match:
            return match.group(1)
    return DEFAULT_REPOSITORY


def http_json(url):
    """GET one URL and read it as JSON. Returns (data, error text)."""
    request = urllib.request.Request(url, headers={"User-Agent": "macenc", "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as answer:
            return json.loads(answer.read().decode("utf-8", "replace")), None
    except urllib.error.HTTPError as error:
        return None, f"GitHub answered {error.code} ({error.reason})"
    except (urllib.error.URLError, OSError, ValueError, TimeoutError) as error:
        return None, str(getattr(error, "reason", error))


def https_versions(where=None, limit=LISTED_VERSIONS):
    """[(version, tag)] of the newest releases on GitHub, newest first. [] when it can't be read.

    Tries the releases first (their notes come along with them) and falls back to the plain tag list,
    which GitHub serves for every repository whether or not anyone published a release. `where` is
    "owner/name"; left empty it is worked out from this install's setting or its own clone.
    """
    where = where or repository()
    data, _ = http_json(API.format(owner=where.split("/")[0], repo=where.split("/")[1]) + "/releases?per_page=30")
    tags = []
    if isinstance(data, list):
        for release in data:
            tag = str((release or {}).get("tag_name") or "").lstrip("v")
            if re.fullmatch(r"[0-9]+(\.[0-9]+)*", tag):
                tags.append(tag)
    if not tags:                                   # no releases published: use the tags
        data, _ = http_json(API.format(owner=where.split("/")[0], repo=where.split("/")[1]) + "/tags?per_page=30")
        if isinstance(data, list):
            tags = [str((tag or {}).get("name") or "").lstrip("v") for tag in data]
            tags = [tag for tag in tags if re.fullmatch(r"[0-9]+(\.[0-9]+)*", tag)]
    tags.sort(key=version_parts, reverse=True)
    return [(tag, f"v{tag}") for tag in tags[:limit]]


def https_latest(where=None):
    versions = https_versions(where, 1)
    return versions[0][0] if versions else None


# ------------------------------------------------------------ reporting ----
def remember(con, key, value):
    con.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", (key, str(value)))


def recall(con, key, default=""):
    row = con.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else default


def status(force=False):
    """What the About page shows: {version, latest, update_available, checked_at, ...}.

    force=True asks the remote now (the "check for updates" button). Otherwise a remembered answer is
    returned, so opening the page never waits on the network.
    """
    import macenc_core as core
    cfg = core.load_config()
    settings = cfg.get("self_update") or {}
    version = current_version()
    with core.db() as con:
        known = recall(con, MEMORY_KEY)
        last_error = recall(con, MEMORY_KEY + "_error")
        checked_at = recall(con, MEMORY_KEY + "_at")
    if force or not checked_at or (time.time() - float(checked_at)) > CHECK_EVERY:
        return check_now(save=True)          # never hold the database open while git runs
    return {
        "version": version,
        "latest": known or None,
        "update_available": bool(known and newest_than(known, version)),
        "auto": bool(settings.get("auto", False)),
        "checked_at": float(checked_at) if checked_at else None,
        "last_error": last_error or None,
        "git": is_git_checkout(),
        "repository": repository(cfg),
        "source": "git" if is_git_checkout() else "github",
        "busy": workers_encoding(),
        "update_record": pending(),          # 1.40.1: an update whose survival is still being checked
    }


def check_now(save=True):
    """Fetch the remote and compare. Returns the same dictionary the About page shows."""
    import macenc_core as core
    cfg = core.load_config()
    settings = cfg.get("self_update") or {}
    version = current_version()
    answer = {"version": version, "latest": None, "update_available": False,
              "auto": bool(settings.get("auto", False)), "checked_at": time.time(),
              "last_error": None, "git": is_git_checkout(), "busy": workers_encoding(),
              "repository": repository(cfg), "source": "git" if is_git_checkout() else "github",
              "update_record": pending()}
    latest, error = newest_release()
    answer["latest"] = latest
    answer["update_available"] = bool(latest and version and newest_than(latest, version))
    answer["last_error"] = error
    if save:
        with core.db() as con:
            remember(con, MEMORY_KEY, answer["latest"] or "")
            remember(con, MEMORY_KEY + "_at", answer["checked_at"])
            remember(con, MEMORY_KEY + "_error", answer["last_error"] or "")
    return answer


def newest_release():
    """(version or None, error message or None): the newest release, from git first, then GitHub.

    A clone is asked over SSH because that is what it already has credentials for; anything without a
    clone (an unzipped tarball) asks GitHub over plain HTTPS, and a clone whose remote cannot be
    reached falls back to HTTPS too rather than giving up.
    """
    if is_git_checkout():
        ok, _ = git("fetch", "--tags", "origin", timeout=180)
        latest = remote_version() if ok else None
        if latest:
            return latest, None
        latest = https_latest()
        return latest, None if latest else (
            "Could not reach the repository (no network, or the SSH key for it is not accepted here). "
            "Your version is unchanged.")
    latest = https_latest()
    if latest:
        return latest, None
    return None, ("Could not reach GitHub (no network, or it is blocked here). Your version is "
                  "unchanged. This install has no git clone, so there is nowhere else to look.")


def workers_encoding():
    """True while a GPU is working on a file: restarting the dashboard then waits for it to finish.

    The workers are systemd user services named media-encode@<worker>.service (install.sh writes them),
    so this asks systemd rather than starting anything itself. A worker that is merely waiting for a
    file still counts as busy only when it is running an encoder, which is what its command line shows.
    """
    units = sorted((Path.home() / ".config" / "systemd" / "user").glob("media-encode@*.service"))
    if not units:                       # nothing installed here: fall back to asking macenc itself
        try:
            import macenc_web as web
            return any(worker["state"] == "running" for worker in
                       [web.ENCODER.worker(name) for name in web.worker_map()])
        except Exception:
            return False
    for unit in units:
        try:
            active = subprocess.run(["systemctl", "--user", "is-active", unit.name],
                                    capture_output=True, text=True, timeout=5).stdout.strip()
            if active != "active":
                continue
            pid = subprocess.run(["systemctl", "--user", "show", "-p", "MainPID", "--value", unit.name],
                                 capture_output=True, text=True, timeout=5).stdout.strip()
            command = (Path("/proc") / pid / "cmdline").read_bytes().decode("utf-8", "replace") if pid.isdigit() else ""
        except (OSError, subprocess.SubprocessError):
            continue
        if any(part in command for part in ("encode.sh", "ffmpeg", "ffprobe", "check.py")):
            return True
    return False


# --------------------------------------------------------------- updating ----
def what_is_new(version=None):
    """The CHANGELOG entries newer than `version` (default: everything newer than this copy)."""
    import macenc_core as core
    import macenc_features as features
    text = (APP / "CHANGELOG.md")
    if not text.is_file():
        return ""
    lines = text.read_text(errors="replace").splitlines()
    wanted = version or current_version()
    keeping, keeping_one = [], False
    for line in lines:
        match = re.match(r"^## ([0-9][0-9.]*)", line)
        if match:
            keeping_one = newest_than(match.group(1), wanted)
            if not keeping_one:
                continue
        if keeping_one:
            keeping.append(line)
    return "\n".join(keeping).strip()


def update_to(version=None, force=False):
    """Install `version` (a tag like "1.39.0") and restart the dashboard.

    With force=False it refuses while a GPU is encoding, unless the copy is told to wait.
    Returns a plain-English message for the page.
    """
    import macenc_core as core
    import macenc_features as features
    if not is_git_checkout():
        # An unzipped install: take its release from GitHub over HTTPS instead.
        return update_from_tarball(version, force, repository())
    # Only macenc's own files can get in the way of a checkout: a feature you added is an extra file,
    # so moving version leaves it alone. Anything else you edited here is refused, never overwritten.
    ok, output = git("status", "--porcelain", "--", ".", ":(exclude)features", ":(exclude)web/features")
    if not ok:
        raise ValueError("Could not look at this folder with git: " + (output or "unknown error"))
    if output.strip():
        raise ValueError("These files have been changed here, so an update would overwrite them:\n"
                         + "\n".join(output.strip().splitlines()[:10]))
    wanted = version or remote_version() or https_latest()
    if not wanted:
        raise ValueError("The repository has no releases listed, so there is nothing to update to.")
    if not re.fullmatch(r"[0-9]+(\.[0-9]+)*", wanted):
        raise ValueError(f"{wanted!r} is not a version macenc recognises (expected something like 1.39.0).")
    if version_parts(wanted) < version_parts(current_version()) and not force:
        raise ValueError(f"Going back from {current_version()} to {wanted}: press it again to confirm "
                         f"(the older version keeps everything in your data folder).")
    before = current_version()               # what is here now, for the record that undoes this
    ok, output = git("checkout", "--quiet", f"v{wanted}")
    if not ok:
        raise ValueError(f"Could not move to version {wanted}: " + (output or "unknown error"))
    now = current_version()
    # Written BEFORE the restart, so a version that cannot come up is put back by the next start
    # (see check_survived). A clone is put back with git, which is exact.
    remember_pending(now, before, [], "", how="git")
    core.audit("updated", f"{before} -> {now} (git)")
    core.log_line(f"Update: macenc moved to version {now} (from the {wanted} release) by the About page")
    restart_soon(f"Updating to version {now}…")
    return {"message": f"Updating to version {now}. The dashboard restarts in a moment; your data, "
                       f"settings and running encodes are untouched.", "version": now, "restarting": True}


def restart_dashboard(message="Restarting macenc…"):
    """Restart this copy's dashboard from a thread, so the answer reaches the browser first."""
    import macenc_core as core
    core.log_line("Restart asked for from the About page")
    restart_soon(message)
    return {"message": f"{message} The page reloads itself in a few seconds.", "restarting": True}


def restart_soon(message, delay=1.5):
    def work():
        time.sleep(delay)
        try:
            subprocess.Popen(["systemctl", "--user", "--no-block", "restart", UNIT])   # systemd finishes it after we exit
        except OSError:
            pass
    threading.Thread(target=work, daemon=True).start()
    return message


def unpack_release(archive, stage):
    """Unpack a release tarball into stage, safely (1.48.4).

    Python's tarfile with the "data" filter rejects absolute paths, ../ members,
    device files, setuid bits and links that escape the destination — a bare
    `tar -xzf` does not. Raises OSError or tarfile.TarError on a bad archive.
    """
    with tarfile.open(archive, "r:gz") as tar:
        tar.extractall(stage, filter="data")


# ------------------------------------------- installing from a tarball (1.40.0) ----
# An install with no .git folder cannot be moved between versions with git, so the release is
# downloaded to a temporary folder, checked, and swapped in. The old program files are kept beside
# the new ones until the dashboard has come back up on the new version; if it does not, they go back.
KEPT = ".macenc-update"                     # lives in the data folder, never inside the program folder


def download_release(version, where=None):
    """Download one release tarball to a temporary folder and unpack it. Returns (folder, error).

    The tarball GitHub serves for a tag has one top folder ("<repo>-<version>/"); that is what is
    returned. Nothing is written into this install yet.
    """
    name = where or repository()
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", name):
        return None, f"{name!r} is not a repository written as owner/name"
    owner, repo = name.split("/")[:2]
    url = TAG_ARCHIVE.format(owner=owner, repo=repo, version=version)
    stage = Path(tempfile.mkdtemp(prefix="macenc-update-", dir=str(core.DATA)))
    archive = stage / f"macenc-{version}.tar.gz"
    request = urllib.request.Request(url, headers={"User-Agent": "macenc"})
    try:
        with urllib.request.urlopen(request, timeout=300) as answer, open(archive, "wb") as target:
            shutil.copyfileobj(answer, target)
    except (urllib.error.URLError, OSError, TimeoutError) as error:
        shutil.rmtree(stage, ignore_errors=True)
        return None, f"could not download the release: {getattr(error, 'reason', error)}"
    try:
        unpack_release(archive, stage)
    except (OSError, tarfile.TarError) as error:
        shutil.rmtree(stage, ignore_errors=True)
        return None, f"could not unpack the release: {error}"
    folders = [path for path in stage.iterdir() if path.is_dir()]
    if len(folders) != 1:
        shutil.rmtree(stage, ignore_errors=True)
        return None, "the release archive did not unpack to one folder"
    return folders[0], None


def check_release(folder, version):
    """Is what was downloaded actually this version of macenc? Raises ValueError in plain English."""
    if not re.fullmatch(r"[0-9]+(\.[0-9]+)*", version or ""):
        raise ValueError(f"{version!r} is not a version macenc recognises (expected something like 1.40.0).")
    core_file = folder / "macenc_core.py"
    if not core_file.is_file():
        raise ValueError("The download did not contain macenc_core.py, so it is not a macenc release.")
    text = core_file.read_text(errors="replace")
    match = VERSION_IN_FILE.search(text)
    if not match:
        raise ValueError("The download has no version line, so it cannot be checked.")
    if match.group(1) != version:
        raise ValueError(f"The download says version {match.group(1)}, but {version} was asked for.")
    for needed in ("web/index.html", "web/macenc_web.py", "install.sh"):
        if not (folder / needed).is_file():
            raise ValueError(f"The download is missing {needed}, so it is not a whole macenc release.")
    return match.group(1)


def swap_in(folder, version):
    """Move this install's program files aside and put the downloaded ones in their place.

    Only files the release carries are touched, so anything you keep beside macenc (your own notes,
    .bak files, a hand-made script) is left exactly where it is. The old copies are kept in
    <data>/.macenc-update/<version>/ so the update can be undone.
    """
    carried = sorted({str(path.relative_to(folder)) for path in folder.rglob("*") if path.is_file()})
    kept_from = core.DATA / KEPT / version
    kept_from.mkdir(parents=True, exist_ok=True)
    moved = []
    for name in carried:
        old = APP / name
        if not old.is_file():
            continue
        destination = kept_from / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(old), str(destination))
        moved.append(name)
    try:
        for name in carried:
            source, target = folder / name, APP / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            os.chmod(target, os.stat(source).st_mode)
    except OSError:
        for name in moved:                       # put back what we moved, then give up
            standing = APP / name
            if not standing.exists():
                shutil.move(str(kept_from / name), str(standing))
        raise
    return moved, kept_from


def remember_pending(version, was, moved, kept_from, how="tarball"):
    """Write down that an update is about to restart the dashboard (1.40.1).

    This is the part that makes an update survivable: the record is on disk before the restart, so if
    the new version never comes up, the next start can read it and put the old files back. `was` is the
    version being replaced, `moved` lists the files that were set aside, and `how` says whether this
    install is a git clone (put back with git) or an unzipped copy (put back from kept copies).
    """
    payload = {"version": version, "was": was, "moved": list(moved), "at": time.time(),
               "starts": 0, "kept": str(kept_from), "how": how}
    (core.DATA / PENDING).write_text(json.dumps(payload, indent=1))
    return payload


def forget_pending():
    try:
        (core.DATA / PENDING).unlink()
    except OSError:
        pass


def pending():
    """What the last tarball update recorded, or None. A damaged record is treated as nothing."""
    try:
        return json.loads((core.DATA / PENDING).read_text())
    except (OSError, ValueError):
        return None


def undo_pending():
    """Put back what the last update did. Returns what it did, or None.

    Called when this version of macenc starts and finds a record that was never cleared: the update
    replaced the program files and then the dashboard failed to come up on them. Nothing of the user's
    is touched — only the files the update itself replaced.

    A git clone is put back with git, which is exact: `git checkout <the version it was on>`. An
    unzipped copy has no history to fall back on, so its kept copies under <data>/.macenc-update/ are
    copied back over the files that were replaced.
    """
    record = pending()
    if not record:
        return None
    was = record.get("was")
    if record.get("how") == "git" and was and re.fullmatch(r"[0-9]+(\.[0-9]+)*", was):
        ok, output = git("checkout", "--quiet", f"v{was}")
        if not ok:
            return {"record": record, "restored": [], "kept": "", "error": output}
        return {"record": record, "restored": ["(the whole clone, back to version %s)" % was], "kept": ""}
    kept = Path(record.get("kept") or "")
    restored = []
    if kept.is_dir():
        for name in record.get("moved") or []:
            old, standing = kept / name, APP / name
            if not old.is_file():
                continue
            standing.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(old, standing)
            restored.append(name)
    return {"record": record, "restored": restored, "kept": str(kept)}


def note_survived():
    """Called by a healthy dashboard to say the version it is running came up. (1.40.1)

    The first time this runs for a pending record it only marks it as having come up once, so a version
    that breaks on a later start can still be undone. It is cleared after the version has come up
    STARTS_BEFORE_SURE times, which is taken as good enough.
    """
    record = pending()
    if not record:
        return None
    record["starts"] = int(record.get("starts") or 0) + 1
    record["up"] = True
    if record["starts"] >= STARTS_BEFORE_SURE:
        forget_pending()                      # this version has come up enough times
        return None
    (core.DATA / PENDING).write_text(json.dumps(record, indent=1))
    return None


def check_survived():
    """Run when the dashboard starts. Undoes the last update if it did not survive. (1.40.1)

    An update writes a record and restarts the dashboard. If the new version cannot start at all the
    record is still on disk, so the first thing a start does is look for it and put the old files back.
    The record is kept until the new version has come up STARTS_BEFORE_SURE times (see note_survived),
    so an update that starts fine but breaks later can still be undone.

    Returns a plain-English message when it undid something, for the log.
    """
    record = pending()
    if not record:
        return None
    if record.get("up"):
        return None                           # this version has already come up: nothing to undo
    result = undo_pending()
    if not result:
        return None
    if result.get("error"):
        # Could not put it back (a clone whose git failed, say). Leave the record so it is retried.
        core.log_line(f"Update to version {record.get('version')} did not come up and could not be "
                      f"undone: {result['error']}")
        return (f"The update to version {record.get('version')} did not come up, and putting version "
                f"{record.get('was')} back did not work either. This install may need attention.")
    if not result["restored"]:
        forget_pending()                      # nothing to put back: treat the update as done
        return None
    core.log_line(f"Update to version {record.get('version')} did not come up: "
                  f"macenc went back to version {record.get('was')}")
    return (f"The update to version {record.get('version')} did not come up, so macenc put itself back "
            f"to version {record.get('was')}.")


def update_from_tarball(version=None, force=False, where=None):
    """Install `version` over this install by downloading its release. Returns the page's message."""
    version = version or https_latest(where)
    if not version:
        raise ValueError("GitHub could not be reached, so there is no newer version to install.")
    if not re.fullmatch(r"[0-9]+(\.[0-9]+)*", version):
        raise ValueError(f"{version!r} is not a version macenc recognises (expected something like 1.40.0).")
    if version_parts(version) < version_parts(current_version()) and not force:
        raise ValueError(f"Going back from {current_version()} to {version}: press it again to confirm "
                         f"(the older version keeps everything in your data folder).")
    before = current_version()               # what is here now, for the record that undoes this
    folder, error = download_release(version, where)
    if not folder:
        raise ValueError(f"Could not get version {version}: {error}")
    try:
        check_release(folder, version)
        moved, kept_from = swap_in(folder, version)
    except ValueError as error_text:
        shutil.rmtree(folder.parent, ignore_errors=True)
        raise ValueError(str(error_text))
    except OSError as error_text:
        shutil.rmtree(folder.parent, ignore_errors=True)
        raise ValueError(f"Could not put version {version} in place: {error_text}")
    shutil.rmtree(folder.parent, ignore_errors=True)
    (core.DATA / KEPT).mkdir(parents=True, exist_ok=True)
    (core.DATA / KEPT / "last").write_text(version + "\n")
    # Written BEFORE the restart: if this version cannot come up, the next start reads it and puts the
    # old files back (see check_survived). Without it a bad update would leave macenc broken.
    remember_pending(version, before, moved, kept_from)
    core.audit("updated", f"{before} -> {version} (tarball)")
    core.log_line(f"Update: macenc moved to version {version} from its release tarball "
                  f"({len(moved)} files replaced; the old ones are kept in {kept_from})")
    restart_soon(f"Updating to version {version}…", delay=4)
    return {"message": f"Updating to version {version}. The dashboard restarts in a moment; your data, "
                       f"settings and running encodes are untouched, and the previous version is kept "
                       f"so you can go back to it.", "version": version, "restarting": True}


# ------------------------------------------------------------ background ----
def every_six_hours():
    """The job: look for a newer version; install it only when the switch is on."""
    import macenc_core as core
    import macenc_features as features
    cfg = core.load_config()
    settings = cfg.get("self_update") or {}
    answer = check_now(save=True)
    if answer["last_error"] or not answer["update_available"]:
        return
    if not settings.get("auto", False):
        return                                   # the switch is off: the About page will say so
    if workers_encoding():
        return                                   # a file is being encoded: try again next time
    try:
        result = update_to(answer["latest"], force=True)
        core.log_line(f"Update (automatic): {result['message']}")
    except ValueError as error:
        core.log_line(f"Update (automatic) stopped: {error}")


def save_updates(body):
    """POST /api/self-update/save: which repository to update from, and the automatic switch."""
    import macenc_core as core
    cfg = core.load_config()
    settings = cfg.setdefault("self_update", {})
    if "auto" in (body or {}):
        settings["auto"] = bool(body["auto"])
    if "repository" in (body or {}):
        typed = str(body.get("repository") or "").strip().strip("/")
        typed = re.sub(r"^https?://github\.com/", "", typed).removeprefix("github.com/")
        if typed and not re.fullmatch(r"[\w.-]+/[\w.-]+", typed):
            raise ValueError("Write the repository as owner/name, for example macforbe/macforb-media-studio.")
        settings["repository"] = typed
    core.save_config(cfg)
    core.log_line(f"Updates: repository {settings.get('repository') or '(this clone or the official one)'}; "
                  f"installing a new version automatically is {'on' if settings.get('auto') else 'off'}")
    return {"message": f"{'A new version will install itself when no GPU is busy.' if settings.get('auto') else 'A new version will wait for you to press Update.'}",
            "auto": bool(settings.get("auto", False)), "repository": settings.get("repository") or ""}


def api_status(query):
    """GET /api/self-update → the same information the About page shows."""
    force = str((query or {}).get("check", [""])[0]).lower() in ("1", "true", "yes")
    return status(force=force)


def api_update(body):
    """POST /api/self-update/update {version?: "1.39.0"} → install it and restart."""
    import json
    if isinstance(body, (str, bytes)):
        body = json.loads(body or b"{}")
    body = body or {}
    wanted = str(body.get("version") or "").strip()
    return update_to(wanted or None, force=bool(body.get("force")))


def api_restart(body):
    """POST /api/self-update/restart → restart without changing any file."""
    return restart_dashboard()


def api_whats_new(query):
    """GET /api/self-update/whats-new?version=1.38.0 → the CHANGELOG entries since that version."""
    wanted = str((query or {}).get("version", [""])[0]).strip() or None
    text = what_is_new(wanted)
    if not text:
        return {"changes": "", "message": "This copy is already on the newest version."}
    return {"changes": text, "since": wanted or current_version()}


def api_versions(query):
    """GET /api/self-update/versions → the releases you could move to (newest first), for the downgrade list."""
    import macenc_core as core
    cfg = core.load_config()
    version = current_version()
    # what this copy can already see without the network (its own git history), then GitHub's list
    known = local_versions()
    online = {}
    live = str((query or {}).get("live", [""])[0]).lower() in ("1", "true", "yes")
    if live:
        if is_git_checkout():
            online.update(dict(remote_versions()))
        try:
            online.update(dict(https_versions()))      # works with or without a clone
        except Exception:
            pass
    listed = []
    for tag, name in (known or []):
        listed.append({"version": tag, "tag": name, "newer": newest_than(tag, version),
                       "current": tag == version})
    if online:
        seen = {row["version"] for row in listed}
        for tag, name in remote_versions():
            if tag not in seen:
                listed.append({"version": tag, "tag": name, "newer": newest_than(tag, version),
                               "current": tag == version})
    listed.sort(key=lambda row: version_parts(row["version"]), reverse=True)
    return {"current": version, "versions": listed[:LISTED_VERSIONS],
            "git": is_git_checkout(), "auto": bool((cfg.get("self_update") or {}).get("auto", False))}


FEATURE = Feature(
    name="self_update", title="Updates",
    description=("macenc keeps itself up to date. Look for a newer version, read what is in it, and install it "
                 "from the About page — or turn on automatic updating, and a new version installs itself when "
                 "no GPU is busy. An older release can be put back the same way."),
    settings="self_update", defaults={"auto": False},
    fields=[
        {"key": "repository", "type": "text", "label": "Update from this repository",
         "help": "Where this copy looks for newer versions, written as owner/name. Left empty it uses the "
                 "clone it came from, or the official macenc repository."},
        {"key": "auto", "type": "bool", "label": "Update automatically", "switch": True,
         "on": "On: a new version installs itself when no GPU is encoding (the dashboard restarts after the current file).",
         "off": "Off: a new version is only reported. You install it yourself from the About page."},
    ],
    settings_page="general",
    get={"/api/self-update": api_status, "/api/self-update/whats-new": api_whats_new,
         "/api/self-update/versions": api_versions},
    post={"/api/self-update/save": save_updates, "/api/self-update/update": api_update,
          "/api/self-update/restart": api_restart},
    jobs=[{"name": "check", "every": CHECK_EVERY, "run": every_six_hours}],
)