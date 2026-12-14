#!/usr/bin/env python3
"""mediaenc move-data <folder> (1.26.0): move macenc's settings and data to another folder.

  mediaenc move-data /mnt/ssd/macenc-data            move (copy, check, switch)
  mediaenc move-data /mnt/ssd/macenc-data --dry-run  only show what it would do

What it does, in this order, so nothing is lost if it stops half-way:
  1. refuses while any GPU worker is running (stop them first: `mediaenc stop --after`)
  2. stops the dashboard and the hourly scan for the move (they write to the data folder)
  3. copies every item in macenc_core.DATA_ITEMS; the database with SQLite's own backup (safe while open)
  4. checks the copy: every file the same size and content (SHA-256), the database's integrity check
  5. points the settings that named the old folder (temp folder, backup folder, SSH keys) at the new one
  6. writes the new folder into <program folder>/data-folder: from now on every part of macenc uses it
  7. starts the dashboard (and the hourly scan, if it was on) again
The old folder is left as it was: delete its data yourself once you're happy. Nothing in it is removed.
"""
import hashlib, json, os, shutil, sqlite3, subprocess, sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import macenc_core as core  # noqa: E402


def systemctl(*args):
    return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True).stdout.strip()


def ours(unit):
    """Does this systemd unit run this program folder? (A test copy must never stop the real dashboard.)"""
    exec_start = systemctl("show", "-p", "ExecStart", "--value", unit) + systemctl("show", "-p", "ExecStart", "--value",
                                                                                     unit.replace(".timer", ".service"))
    return str(core.APP) + "/" in exec_start


def file_hash(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def files_under(path):
    """Every regular file in a file or folder, as paths relative to it (symlinks are copied as links)."""
    if path.is_file() or path.is_symlink():
        return [Path("")]
    return sorted(p.relative_to(path) for p in path.rglob("*") if p.is_file() and not p.is_symlink())


def running_workers():
    return [worker_id for worker_id, worker in core.workers().items()
            if systemctl("is-active", worker["unit"]) == "active" and ours(worker["unit"])]


def plan(target):
    """Problems that stop the move (plain English), and the items to copy."""
    problems = []
    old = core.DATA.resolve()
    if not target.is_absolute():
        problems.append("Give the new folder as a full path, starting with /.")
    elif target.resolve() == old:
        problems.append(f"That's already the data folder ({old}).")
    elif str(target.resolve()).startswith(str(old) + "/"):
        problems.append("The new folder can't be inside the current data folder.")
    elif target.exists() and any(target.iterdir()):
        problems.append(f"{target} isn't empty. Pick a new or empty folder.")
    busy = running_workers()
    if busy:
        problems.append(f"GPU worker(s) running: {', '.join(busy)}. Stop them first: mediaenc stop --after "
                        "(waits for the current file), then run this again.")
    items = [name for name in core.DATA_ITEMS if (old / name).exists() or (old / name).is_symlink()]
    return problems, items


def copy_item(old, new, name):
    source, destination = old / name, new / name
    destination.parent.mkdir(parents=True, exist_ok=True)
    if name == "macenc.db":
        with sqlite3.connect(source, timeout=30) as source_db, sqlite3.connect(destination) as copy_db:
            source_db.backup(copy_db)
    elif source.is_dir() and not source.is_symlink():
        shutil.copytree(source, destination, symlinks=True)
    else:
        shutil.copy2(source, destination, follow_symlinks=False)
    try:
        shutil.copymode(source, destination)
    except OSError:
        pass


def check_item(old, new, name):
    """'' if the copy is complete and the same, else what's wrong."""
    if name == "macenc.db":
        with sqlite3.connect(new / name) as con:
            result = con.execute("PRAGMA integrity_check").fetchone()[0]
        return "" if result == "ok" else f"database check failed: {result}"
    for relative in files_under(old / name):
        source, copy = old / name / relative, new / name / relative
        if not copy.exists() or source.stat().st_size != copy.stat().st_size:
            if (old / name).is_dir() and not source.exists():
                continue                                   # removed while copying (a lock file): fine
            return f"{name}/{relative} is missing or a different size in the copy"
        if file_hash(source) != file_hash(copy):
            return f"{name}/{relative} differs in the copy"
    return ""


def repoint_settings(new, old):
    """Settings that named the old data folder now name the new one (temp, backups, machine SSH keys)."""
    config_file = new / "config.json"
    if not config_file.exists():
        return []
    cfg = json.loads(config_file.read_text())
    changed = []

    def moved(value):
        return str(new) + value[len(str(old)):] if isinstance(value, str) and (value == str(old) or value.startswith(str(old) + "/")) else value
    for section, key in (("paths", "temp"), ("backup", "folder")):
        if section in cfg and moved(cfg[section].get(key)) != cfg[section].get(key):
            cfg[section][key] = moved(cfg[section][key]); changed.append(f"{section}.{key}")
    for machine_id, machine in (cfg.get("machines") or {}).items():
        if moved(machine.get("key")) != machine.get("key"):
            machine["key"] = moved(machine["key"]); changed.append(f"machines.{machine_id}.key")
    temporary = config_file.with_suffix(".tmp")
    temporary.write_text(json.dumps(cfg, indent=2) + "\n")
    os.chmod(temporary, 0o600)
    temporary.replace(config_file)
    return changed


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0
    if os.environ.get("MACENC_DATA"):
        print("MACENC_DATA is set, so it decides the data folder: change it instead of using move-data.")
        return 1
    target = Path(argv[0]).expanduser()
    dry_run = "--dry-run" in argv[1:]
    old = core.DATA.resolve()
    problems, items = plan(target)
    print(f"Data folder now: {old}\nMove to:         {target}\nItems to copy:   {', '.join(items) or '(none)'}")
    if problems:
        print("\nCan't move yet:\n" + "\n".join(f"  ✗ {problem}" for problem in problems))
        return 1
    if dry_run:
        print("\nDry run: nothing changed.")
        return 0
    web_was_on = ours("macenc-web.service") and systemctl("is-active", "macenc-web.service") == "active"
    timer_was_on = ours("media-encode-scan.timer") and systemctl("is-active", "media-encode-scan.timer") == "active"
    if timer_was_on:
        systemctl("stop", "media-encode-scan.timer", "media-encode-scan.service")
    if web_was_on:
        systemctl("stop", "macenc-web.service")
    try:
        if running_workers():
            raise RuntimeError("a GPU worker started meanwhile; stop it and try again")
        target.mkdir(parents=True, exist_ok=True)
        os.chmod(target, 0o700)                       # it holds passwords and keys
        for name in items:
            print(f"  copying {name}…", flush=True)
            copy_item(old, target, name)
        for name in items:
            problem = check_item(old, target, name)
            if problem:
                raise RuntimeError(problem)
        for folder in ("state", "queue", "tmp", "web", "keys"):
            (target / folder).mkdir(exist_ok=True)
        changed = repoint_settings(target, old)
        pointer = core.APP / "data-folder"
        temporary = pointer.with_suffix(".tmp")
        temporary.write_text(f"{target}\n")
        temporary.replace(pointer)                    # the switch: one rename
        print(f"  ✓ copied and checked {len(items)} item(s)" + (f"; settings updated: {', '.join(changed)}" if changed else ""))
    except Exception as error:
        print(f"\n✗ Move stopped: {error}\nNothing was switched: macenc still uses {old}. "
              f"You can delete the partial copy in {target}.")
        return 1
    finally:
        if web_was_on:
            systemctl("start", "macenc-web.service")
        if timer_was_on:
            systemctl("start", "media-encode-scan.timer")
    print(f"\nDone. macenc now uses {target}.\nThe old copy is still in {old}: delete its data yourself once all is well "
          "(start the GPUs, check the dashboard first).\nIf Radarr/Sonarr run in Docker, change their queue mount to "
          f"{target}/queue:/transcode-queue.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
