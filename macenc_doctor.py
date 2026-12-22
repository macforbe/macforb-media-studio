#!/usr/bin/env python3
"""mediaenc doctor (1.26.0): check everything macenc depends on and say how to fix each problem.

  mediaenc doctor          print ✓ / ! / ✗ per check, with a fix for each problem
  mediaenc doctor --json   the same as JSON (what /api/health gives a logged-in user)

Exit code: 0 all fine, 1 warnings, 2 failures. The dashboard's /api/health uses checks() too
(features/health.py). Every check is read only: it changes nothing.
"""
import json, os, re, shutil, subprocess, sys, time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import macenc_core as core  # noqa: E402

STUCK_MINUTES = 15            # a worker whose progress hasn't moved for this long is stuck
QUEUE_SLOW_HOURS = 6          # queue items waiting longer than this while GPUs run: the queue isn't moving
ERROR_WORDS = re.compile(r"\] (FAIL|Failed|Error|GPU ERROR|Lost|Hardware|Terminating|Could not)\b")


def check(group, name, state, detail="", fix=""):
    """state: ok, warn or fail."""
    return {"group": group, "name": name, "state": state, "detail": detail, "fix": fix}


def systemctl(*args):
    try:
        return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def ago(seconds):
    if seconds < 3600:
        return f"{seconds / 60:.0f} min ago"
    if seconds < 172800:
        return f"{seconds / 3600:.1f} h ago"
    return f"{seconds / 86400:.0f} days ago"


# --------------------------------------------------------------- services ---
def service_checks(cfg):
    group = "Services"
    items = []
    web = systemctl("is-active", "macenc-web.service")
    items.append(check(group, "Dashboard (macenc-web)", "ok" if web == "active" else "fail", web or "unknown",
                       "" if web == "active" else "systemctl --user restart macenc-web   (log: journalctl --user -u macenc-web -n 50)"))
    for worker_id, worker in core.workers(cfg).items():
        unit, state_folder = worker["unit"], core.STATE / worker_id
        name = f"Worker {worker_id} ({worker.get('gpu_name') or 'GPU'})"
        active = systemctl("is-active", unit)
        fault = (state_folder / "gpu-fault").read_text().strip() if (state_folder / "gpu-fault").exists() else ""
        if fault and active != "active":
            if worker.get("cpu"):
                # (1.48.2) A CPU worker has no GPU: this file is left over from before
                # 1.48.1, when music failures were blamed on the GPU. No reboot or
                # driver check helps it — look at what the encoder actually failed on.
                items.append(check(group, name, "fail", f"stopped after repeated ffmpeg failures. {fault}",
                                   f"mediaenc log 50 shows what failed. Then: mediaenc start {worker_id}   (no GPU here: do not check nvidia-smi)"))
            else:
                items.append(check(group, name, "fail", f"stopped by a GPU fault. {fault}", f"Reboot (or check nvidia-smi), then: mediaenc start {worker_id}"))
            continue
        if active != "active":
            failed = active == "failed"
            items.append(check(group, name, "fail" if failed else "warn", active or "stopped",
                               f"mediaenc start {worker_id}" + (f"   (why it failed: journalctl --user -u {unit} -n 50)" if failed else "")))
            continue
        if (state_folder / "offline").exists():
            items.append(check(group, name, "warn", "its machine isn't reachable; retried every 5 minutes",
                               "Check that the other PC is on and reachable over SSH (Settings → Machines & GPUs → Test)."))
            continue
        held = (state_folder / "held").read_text().strip() if (state_folder / "held").exists() else ""
        if held:
            items.append(check(group, name, "warn", f"paused automatically: {held}", "It continues by itself; nothing to do."))
            continue
        if (state_folder / "idle").exists() or not (state_folder / "current.tsv").exists():
            items.append(check(group, name, "ok", "running, waiting for files"))
            continue
        phase = (state_folder / "phase").read_text().strip() if (state_folder / "phase").exists() else "encode"
        progress = state_folder / "progress"
        try:
            quiet = time.time() - progress.stat().st_mtime
        except OSError:
            quiet = 0
        try:
            current = os.path.basename((state_folder / "current.tsv").read_text().split("\t")[0])
        except OSError:
            current = ""
        if phase == "encode" and quiet > STUCK_MINUTES * 60:
            items.append(check(group, name, "fail", f"stuck: no progress for {quiet / 60:.0f} min on {current}",
                               f"mediaenc stop {worker_id} && mediaenc start {worker_id}   (the file starts over; the original is untouched)"))
        else:
            items.append(check(group, name, "ok", f"{phase}: {current}"))
    return items


# ------------------------------------------------------------ scans/queue ---
def scan_and_queue_checks(cfg):
    group = "Scans and queue"
    items = []
    timer_on = systemctl("is-enabled", "media-encode-scan.timer") == "enabled"
    with core.db() as con:
        last_scan = float(core.meta_get(con, "last_scan", 0) or 0)
        queued = con.execute("SELECT path, added FROM queue").fetchall()
    if not timer_on:
        items.append(check(group, "Hourly scan", "warn", "switched off", "mediaenc autoscan on   (or Settings → Library → Scanning)"))
    elif not last_scan:
        items.append(check(group, "Hourly scan", "warn", "hasn't run yet", "mediaenc scan"))
    else:
        age = time.time() - last_scan
        items.append(check(group, "Hourly scan", "ok" if age < 3 * 3600 else "warn", f"last quick scan {ago(age)}",
                           "" if age < 3 * 3600 else "systemctl --user status media-encode-scan.timer; run mediaenc scan by hand"))
    # (1.48.2) Split by kind: music waits for the CPU worker and GPU workers leave
    # it alone on purpose, so a long music backlog with idle GPUs is not a stuck
    # video queue — it usually just means the CPU worker is down.
    count = len(queued)
    oldest_added = min((added for _path, added in queued), default=None)
    music_count = sum(1 for path, _added in queued if core.MUSIC_EXT.search(path or ""))
    if not count:
        items.append(check(group, "Queue", "ok", "empty"))
    else:
        wait = time.time() - (oldest_added or time.time())
        kind_text = f" — {music_count} music, {count - music_count} other" if music_count and music_count < count else " — all music" if music_count else ""
        workers = core.workers(cfg)
        active = [wid for wid, worker in workers.items() if systemctl("is-active", worker["unit"]) == "active"]
        cpu_worker = next((wid for wid, worker in workers.items() if worker.get("cpu")), None)
        if not active:
            items.append(check(group, "Queue", "warn", f"{count} file(s){kind_text}, oldest added {ago(wait)}, but no worker is running", "mediaenc start"))
        elif music_count and cpu_worker and cpu_worker not in active:
            items.append(check(group, "Queue", "warn", f"{count} file(s){kind_text}, oldest added {ago(wait)} — the CPU music worker isn't running, so GPU workers leave the music alone",
                               f"mediaenc start {cpu_worker}"))
        else:
            slow = wait > QUEUE_SLOW_HOURS * 3600
            items.append(check(group, "Queue", "warn" if slow else "ok", f"{count} file(s){kind_text}, oldest added {ago(wait)}",
                               "Some files may be held back on purpose (still copying in, or waiting for the rest of a season). "
                               "If not, look at mediaenc log." if slow else ""))
    return items


# ------------------------------------------------------------------- space ---
def free_space(path):
    probe = path
    while probe and not os.path.exists(probe):
        probe = os.path.dirname(probe)
    usage = shutil.disk_usage(probe or "/")
    return usage.free, usage.total


def space_checks(cfg):
    group = "Free space"
    items = []
    temp = cfg["paths"]["temp"]
    try:
        free, total = free_space(temp)
        state = "ok" if free >= 60e9 else "warn" if free >= 20e9 else "fail"
        items.append(check(group, "Temp folder", state, f"{temp}: {free / 1e9:.0f} GB free",
                           "" if state == "ok" else "Each GPU needs room for one encode: free space there, or pick another drive in Settings → General."))
    except OSError as error:
        items.append(check(group, "Temp folder", "fail", f"{temp}: {error}", "Settings → General → Temp encode folder"))
    try:
        free, total = free_space(str(core.DATA))
        items.append(check(group, "Data folder", "ok" if free >= 2e9 else "fail", f"{core.DATA}: {free / 1e9:.1f} GB free",
                           "" if free >= 2e9 else "The database and log live here: free some space."))
    except OSError as error:
        items.append(check(group, "Data folder", "fail", f"{core.DATA}: {error}"))
    seen = set()
    for folder in core.watch_folders(cfg):
        if not os.path.isdir(folder):
            items.append(check(group, f"Watch folder {folder}", "fail", "missing (drive not mounted?)",
                               "Mount the drive, or remove the folder in Settings → Library → Watch folders."))
            continue
        try:
            device = os.stat(folder).st_dev
            if device in seen:
                continue
            seen.add(device)
            free, total = free_space(folder)
        except OSError as error:
            items.append(check(group, f"Watch folder {folder}", "fail", str(error)))
            continue
        share = free / total if total else 1
        # replacing a file needs room for the new one next to the old one for a moment
        state = "ok" if free >= 50e9 and share >= 0.02 else "warn" if free >= 15e9 else "fail"
        items.append(check(group, f"Drive of {folder}", state, f"{free / 1e9:.0f} GB free ({share:.0%})",
                           "" if state == "ok" else "Replacing a file needs room for the new copy for a moment: free some space on this drive."))
    return items


# --------------------------------------------------------------------- GPUs ---
GPU_QUERY = "--query-gpu=uuid,name,temperature.gpu"


def read_gpus(machine):
    """[(uuid, name, temperature)] on one machine, or None if it can't be asked."""
    if machine["type"] == "ssh":
        code, output, _ = core.run_on(machine, f"nvidia-smi {GPU_QUERY} --format=csv,noheader,nounits", timeout=15)
    else:
        try:
            result = subprocess.run(["nvidia-smi", GPU_QUERY, "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=10)
            code, output = result.returncode, result.stdout
        except (OSError, subprocess.SubprocessError):
            code, output = 1, ""
    if code != 0:
        return None
    gpus = []
    for line in output.splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) >= 3:
            try:
                gpus.append((parts[0], parts[1], float(parts[2])))
            except ValueError:
                gpus.append((parts[0], parts[1], None))
    return gpus


def gpu_checks(cfg):
    group = "GPUs"
    items = []
    heat = cfg["heat"]
    pause_at = float(heat.get("pause_at", 85))
    machines = core.machines(cfg)
    workers = core.workers(cfg)
    used_machines = {worker["machine"] for worker in workers.values() if not worker.get("cpu")}
    for machine_id, machine in machines.items():
        if machine_id not in used_machines:
            continue
        gpus = read_gpus(machine)
        label = machine.get("name", machine_id)
        if gpus is None:
            items.append(check(group, f"GPUs on {label}", "fail", "nvidia-smi didn't answer" + (" over SSH" if machine["type"] == "ssh" else ""),
                               "Is that PC on, and does `ssh` work (Settings → Machines & GPUs → Test)?" if machine["type"] == "ssh"
                               else "Check the NVIDIA driver: nvidia-smi"))
            continue
        uuids = {uuid: (name, temperature) for uuid, name, temperature in gpus}
        for worker_id, worker in workers.items():
            if worker["machine"] != machine_id or worker.get("cpu"):
                continue                       # (the CPU-only music worker has no GPU to check)
            uuid = worker.get("gpu_uuid")
            found = uuids.get(uuid) if uuid else (gpus[0][1], gpus[0][2]) if len(gpus) == 1 else None
            if not found:
                items.append(check(group, f"GPU of worker {worker_id}", "fail", f"{worker.get('gpu_name') or uuid} not found on {label}",
                                   "Re-tick the GPU in Settings → Machines & GPUs (after a driver or hardware change)."))
                continue
            name, temperature = found
            if temperature is None:
                items.append(check(group, f"{name} ({worker_id})", "ok", "visible (no temperature reading)"))
            elif temperature >= pause_at:
                items.append(check(group, f"{name} ({worker_id})", "fail", f"{temperature:.0f} °C (pauses at {pause_at:.0f} °C)",
                                   "Check its fans and airflow. " + ("The heat guard pauses it until it cools down." if heat.get("enabled", True)
                                                                     else "The heat guard is off: Settings → GPUs & machines → GPU temperature.")))
            elif temperature >= pause_at - 5:
                items.append(check(group, f"{name} ({worker_id})", "warn", f"{temperature:.0f} °C, close to the {pause_at:.0f} °C limit",
                                   "Check its fans and airflow."))
            else:
                items.append(check(group, f"{name} ({worker_id})", "ok", f"{temperature:.0f} °C"))
    if not workers:
        items.append(check(group, "GPU workers", "warn", "none set up", "Settings → Machines & GPUs: tick a GPU (or run the Setup wizard)."))
    return items


# ------------------------------------------------------------ other apps ---
def reachable(url, timeout=4):
    import urllib.error, urllib.request
    try:
        urllib.request.urlopen(url, timeout=timeout)
        return True
    except urllib.error.HTTPError:
        return True                  # it answered (401 without a key): it's there
    except Exception:
        return False


def app_checks(cfg):
    group = "Other apps (only if set up)"
    items = []
    import arr_notify
    for app, label in (("radarr", "Radarr"), ("sonarr", "Sonarr")):
        url = cfg["arr"][app]["url"]
        if not arr_notify.api_key(cfg, app) or not url:
            continue
        ok = reachable(url.rstrip("/") + "/ping")
        items.append(check(group, label, "ok" if ok else "warn", url + (" · reachable" if ok else " · not answering"),
                           "" if ok else f"Is {label} running? (docker ps / its address in Settings → Integrations)"))
    plex = cfg["plex"]
    if plex.get("enabled") and plex.get("token"):
        ok = reachable(plex["url"].rstrip("/") + "/identity")
        items.append(check(group, "Plex", "ok" if ok else "warn", plex["url"] + (" · reachable" if ok else " · not answering"),
                           "" if ok else "Is Plex Media Server running? Check its address in Settings → Integrations → Plex."))
    return items


# --------------------------------------------------------------- the log ---
def log_checks(cfg):
    group = "Encode log"
    since = time.time() - 86400
    errors = []
    try:
        with open(core.LOG, "rb") as log:
            log.seek(0, 2)
            log.seek(max(0, log.tell() - 3_000_000))         # the last ~3 MB is well over a day
            for line in log.read().decode(errors="replace").splitlines():
                if not ERROR_WORDS.search(line):
                    continue
                try:
                    when = time.mktime(time.strptime(line[:19], "%Y-%m-%d %H:%M:%S"))
                except ValueError:
                    continue
                if when >= since:
                    errors.append(line)
    except OSError:
        return [check(group, "Errors in the last 24 h", "ok", "no log yet")]
    if not errors:
        return [check(group, "Errors in the last 24 h", "ok", "none")]
    return [check(group, "Errors in the last 24 h", "warn", f"{len(errors)}; last: {errors[-1][:160]}",
                  "mediaenc log 200 shows what happened around it. A failed file is retried later or skipped; "
                  "the original is never touched.")]


def backup_checks(cfg):
    """(1.50.0) The newest backup must exist and pass its check. Read only."""
    group = "Backups"
    try:
        import macenc_backup
        result = macenc_backup.verify_latest(cfg)
    except Exception as error:
        return [check(group, "Latest backup", "fail", f"couldn't verify it: {error}", "Run a backup now (Settings → General → Backup), then check again.")]
    if not result.get("name"):
        return [check(group, "Latest backup", "warn", "no backups yet", "Settings → General → Backup: turn backups on, then \"Back up now\".")]
    if result["ok"]:
        return [check(group, "Latest backup", "ok", f"{result['name']} verified ({result.get('size', 0) / 1e6:.1f} MB)")]
    return [check(group, "Latest backup", "fail", f"{result['name']}: " + "; ".join(result["problems"]),
                  "Restore an older backup from the Backups tab, or run a backup now.")]


def setup_checks(cfg):
    group = "This install"
    items = [check(group, "Data folder", "ok" if os.access(core.DATA, os.W_OK) else "fail", str(core.DATA),
                   "" if os.access(core.DATA, os.W_OK) else "macenc can't write there: check its owner (ls -ld).")]
    try:
        import macenc_features
        errors = macenc_features.load_errors()
        items.append(check(group, "Features", "warn" if errors else "ok",
                           "; ".join(errors) if errors else ", ".join(macenc_features.all_features()) or "none",
                           "Fix or remove the file(s) named in features/ (a broken feature is left out)." if errors else ""))
    except Exception as error:
        items.append(check(group, "Features", "warn", str(error)))
    import macenc_requirements
    missing = [item["name"] for item in macenc_requirements.checks(cfg) if item.get("state") == "missing"]
    items.append(check(group, "Required software", "fail" if missing else "ok", ", ".join(missing) or "all present",
                       "See the dashboard's Requirements tab for how to install each." if missing else ""))
    return items


SECTIONS = (setup_checks, service_checks, gpu_checks, space_checks, scan_and_queue_checks, app_checks, backup_checks, log_checks)


def checks(cfg=None):
    """Every check, in the order printed. A check that crashes shows up as a failure instead of stopping the rest."""
    cfg = cfg or core.load_config()
    items = []
    for section in SECTIONS:
        try:
            items += section(cfg)
        except Exception as error:
            items.append(check("macenc doctor", section.__name__, "fail", f"{type(error).__name__}: {error}",
                               "This check itself failed: please report it."))
    return items


def overall(items):
    states = {item["state"] for item in items}
    return "fail" if "fail" in states else "warn" if "warn" in states else "ok"


def main(argv):
    items = checks()
    status = overall(items)
    if "--json" in argv:
        print(json.dumps({"status": status, "version": core.VERSION, "checks": items}, indent=1))
    else:
        marks = {"ok": "\033[32m✓\033[0m", "warn": "\033[33m!\033[0m", "fail": "\033[31m✗\033[0m"}
        if not sys.stdout.isatty():
            marks = {"ok": "✓", "warn": "!", "fail": "✗"}
        group = None
        for item in items:
            if item["group"] != group:
                group = item["group"]
                print(f"\n{group}")
            print(f"  {marks[item['state']]} {item['name']}: {item['detail']}")
            if item["fix"] and item["state"] != "ok":
                print(f"      fix: {item['fix']}")
        words = {"ok": "All good.", "warn": "Working, with warnings above.", "fail": "Problems found above."}
        print(f"\nmacenc {core.VERSION} · data in {core.DATA} · {words[status]}")
    return {"ok": 0, "warn": 1, "fail": 2}[status]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
