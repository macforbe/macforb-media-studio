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

Nothing is downloaded from a web site: this uses git, and the git address is the one this copy was
cloned from. If the folder is not a git checkout (an unzipped tarball), the card says so and the
buttons explain what to do instead.
"""
import os
import re
import subprocess
import threading
import time
from pathlib import Path

import macenc_core as core
from macenc_features import Feature

APP = core.APP                              # this copy's own folder, wherever it is installed
UNIT = "macenc-web"                      # the dashboard service (install.sh writes it)
CHECK_EVERY = 6 * 3600                   # the background job's gap: six hours
LISTED_VERSIONS = 20                     # how many older releases the downgrade list offers
VERSION_IN_FILE = re.compile(r'^VERSION = "([0-9][0-9.]*)"', re.M)   # ^ means "start of a line" here

# What a check or an update last did. Kept in the database so a restart of the dashboard does not
# lose it, and so the background job and the buttons agree on what was seen.
MEMORY_KEY = "self_update"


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
        "busy": workers_encoding(),
    }


def check_now(save=True):
    """Fetch the remote and compare. Returns the same dictionary the About page shows."""
    import macenc_core as core
    cfg = core.load_config()
    settings = cfg.get("self_update") or {}
    version = current_version()
    answer = {"version": version, "latest": None, "update_available": False,
              "auto": bool(settings.get("auto", False)), "checked_at": time.time(),
              "last_error": None, "git": is_git_checkout(), "busy": workers_encoding()}
    if not answer["git"]:
        answer["last_error"] = ("This macenc folder is not a git checkout, so it cannot look for updates "
                                "by itself. Unpack a newer release over it (or clone the repository here).")
        if save:
            with core.db() as con:
                remember(con, MEMORY_KEY + "_at", answer["checked_at"])
                remember(con, MEMORY_KEY + "_error", answer["last_error"])
        return answer
    ok, _ = git("fetch", "--tags", "origin", timeout=180)
    if not ok:
        answer["last_error"] = ("Could not reach the repository (no network, or the SSH key for it is "
                                "not accepted here). Your version is unchanged.")
    else:
        latest = remote_version()
        answer["latest"] = latest
        answer["update_available"] = bool(latest and version and newest_than(latest, version))
    if save:
        with core.db() as con:
            remember(con, MEMORY_KEY, answer["latest"] or "")
            remember(con, MEMORY_KEY + "_at", answer["checked_at"])
            remember(con, MEMORY_KEY + "_error", answer["last_error"] or "")
    return answer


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
        raise ValueError("This folder is not a git checkout, so macenc cannot update itself here. "
                         "Unpack a newer release over it instead.")
    # Only macenc's own files can get in the way of a checkout: a feature you added is an extra file,
    # so moving version leaves it alone. Anything else you edited here is refused, never overwritten.
    ok, output = git("status", "--porcelain", "--", ".", ":(exclude)features", ":(exclude)web/features")
    if not ok:
        raise ValueError("Could not look at this folder with git: " + (output or "unknown error"))
    if output.strip():
        raise ValueError("These files have been changed here, so an update would overwrite them:\n"
                         + "\n".join(output.strip().splitlines()[:10]))
    wanted = version or remote_version()
    if not wanted:
        raise ValueError("The repository has no releases listed, so there is nothing to update to.")
    if not re.fullmatch(r"[0-9]+(\.[0-9]+)*", wanted):
        raise ValueError(f"{wanted!r} is not a version macenc recognises (expected something like 1.39.0).")
    if version_parts(wanted) < version_parts(current_version()) and not force:
        raise ValueError(f"Going back from {current_version()} to {wanted}: press it again to confirm "
                         f"(the older version keeps everything in your data folder).")
    ok, output = git("checkout", "--quiet", f"v{wanted}")
    if not ok:
        raise ValueError(f"Could not move to version {wanted}: " + (output or "unknown error"))
    now = current_version()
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
    """POST /api/self-update/save: the automatic-update switch."""
    import macenc_core as core
    cfg = core.load_config()
    value = bool((body or {}).get("auto", False))
    cfg.setdefault("self_update", {})["auto"] = value
    core.save_config(cfg)
    core.log_line(f"Updates: installing a new version automatically is {'on' if value else 'off'}")
    return {"message": f"{'A new version will install itself when no GPU is busy.' if value else 'A new version will wait for you to press Update.'}",
            "auto": value}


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
    # what this copy can already see without the network, then the remote's list if it answers
    known = local_versions()
    online = {}
    if is_git_checkout() and str((query or {}).get("live", [""])[0]).lower() in ("1", "true", "yes"):
        online = dict(remote_versions())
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