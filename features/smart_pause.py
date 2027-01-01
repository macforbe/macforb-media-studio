"""Smart pause (1.68.0): pause encoding while someone plays a game or another app works the graphics card.

The guard (macenc_guard.py, every 15 s in the dashboard) asks the "hold_worker" hook why a worker should be
paused. This feature looks at the PC that worker runs on (over SSH for other PCs) and answers:
  games  a Steam game, one that uses GameMode, a Windows game (Wine/Proton), an emulator, or a program you
         named: every worker on that PC pauses, the CPU one too.
  apps   another program is computing on the same card (local AI, rendering): that card's worker pauses. An app
         that only keeps a model loaded and does nothing doesn't count.
The encode is frozen in place and continues a few minutes after the last sign of use.

The PC itself does the looking (script() below), so only the names that matched are sent back, never the
list of everything running. "Encode anyway" ignores all this for two hours.
"""
import re, shlex, subprocess, threading, time

from macenc_features import Feature

LOOK_EVERY = 14        # seconds: one look per round of the guard, shared by the workers of a PC
RETRY_AFTER = 120      # seconds to leave a PC alone after it didn't answer
BUSY_PERCENT = 20      # a program computing less than this doesn't count
SKIP_HOURS = 2
GAMES = ("sober", "retroarch", "dolphin-emu", "pcsx2-qt", "rpcs3", "cemu", "ryujinx", "duckstation-qt", "ppsspp", "xemu")
# macenc's own encodes, and Plex (it has its own setting: Settings → Plex → give way)
NOT_OTHERS = r"ffmpeg|ffprobe|Plex|Transcoder|nvidia-smi"
NOT_GAMES = r"system32|launcher|webhelper|steam\.exe|battle\.net|explorer\.exe"

_lock = threading.Lock()
_seen = {}             # machine id → {"looked", "retry", "game": (time, name), "apps": {gpu uuid: (time, name)}, "busy": {gpu uuid: looks}}
_holding = {}          # worker id → (time, reason)


def names(settings):
    return [name.strip() for name in str(settings.get("names") or "").split(",") if name.strip()]


def script(own_names=()):
    """Shell lines to run on a PC. They print "gpu <index> <uuid>", "app <index> <percent> <name>" and "game <name>"."""
    # process names are cut to 15 characters by Linux
    wanted = " ".join("-e " + shlex.quote(name[:15]) for name in (*GAMES, *own_names))
    return f"""
nvidia-smi --query-gpu=index,uuid --format=csv,noheader 2>/dev/null | sed 's/^/gpu /; s/,//'
use=$(nvidia-smi pmon -c 1 -s u 2>/dev/null | grep -v '^#')
echo "$use" | awk '$3 == "C" && $4 + 0 >= {BUSY_PERCENT} {{print "app", $1, $4, $NF}}' | grep -vE {shlex.quote(NOT_OTHERS)}
ps -eo args= | grep -oE 'SteamLaunch AppId=[0-9]+' | head -1 | sed 's/.*/game Steam/'
ps -eo comm= | grep -ixF {wanted} | sort -u | sed 's/^/game /'
pids=$(echo "$use" | awk '$3 ~ /G/ {{print $2}}' | paste -sd, -)
[ -n "$pids" ] && ps -o args= -p "$pids" | grep -iE '\\.exe' | grep -viE {shlex.quote(NOT_GAMES)} | head -1 | sed 's/.*/game Windows/'
pgrep -x gamemoded >/dev/null 2>&1 && gamemoded -s 2>/dev/null | grep -q 'is active' && echo 'game GameMode'
echo done
"""


def parse(output):
    """What script() printed → {"games": [name], "apps": {gpu uuid: name}}; None when it didn't finish."""
    lines = [line.split(None, 3) for line in output.splitlines() if line.strip()]
    if ["done"] not in lines:
        return None
    gpus = {line[1]: line[2] for line in lines if line[0] == "gpu" and len(line) == 3}
    found = {"games": [], "apps": {}}
    for line in lines:
        if line[0] == "game" and len(line) > 1:
            found["games"].append(" ".join(line[1:]))
        elif line[0] == "app" and len(line) == 4 and line[1] in gpus:
            found["apps"].setdefault(gpus[line[1]], line[3])
    return found


def run_script(machine, text):
    """The script's output, run on this PC or over SSH; "" when that fails."""
    import macenc_core as core
    try:
        if machine["type"] == "ssh":
            return core.run_on(machine, text, timeout=10)[1]
        return subprocess.run(["sh", "-c", text], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def look(machine_id, cfg):
    """What was last seen on this PC, looking again when it's time. A PC that doesn't answer adds nothing new."""
    import macenc_core as core
    with _lock:
        seen = _seen.setdefault(machine_id, {"looked": 0, "retry": 0, "game": None, "apps": {}, "busy": {}})
        now = time.time()
        if now - seen["looked"] < LOOK_EVERY or now < seen["retry"]:
            return seen
        found = parse(run_script(core.machines(cfg)[machine_id], script(names(cfg["smart_pause"]))))
        seen["looked"] = now
        if found is None:
            seen["retry"] = now + RETRY_AFTER
            return seen
        if found["games"]:
            # a name you typed or a known one says more than "GameMode"
            best = next((name for name in found["games"] if name not in ("GameMode", "Windows", "Steam")), "")
            seen["game"] = (now, best)
        seen["busy"] = {gpu: seen["busy"].get(gpu, 0) + 1 for gpu in found["apps"]}
        for gpu, name in found["apps"].items():
            # twice in a row, so one quick chat answer doesn't stop an encode; once paused, any use keeps it waiting
            recent = gpu in seen["apps"] and now - seen["apps"][gpu][0] < wait_seconds(cfg)
            if seen["busy"][gpu] >= 2 or recent:
                seen["apps"][gpu] = (now, name)
        return seen


def wait_seconds(cfg):
    return max(0, int(cfg["smart_pause"].get("wait", 3))) * 60


def skip_file():
    import macenc_core as core
    return core.STATE / "smart-pause-skip"


def skip_until():
    """When "Encode anyway" ends (a time), or 0."""
    try:
        until = float(skip_file().read_text())
    except (OSError, ValueError):
        return 0
    return until if until > time.time() else 0


def reason_for(worker_id, cfg):
    import macenc_core as core
    settings = cfg["smart_pause"]
    worker = core.workers(cfg).get(worker_id)
    if not settings.get("enabled") or skip_until() or not worker or worker["machine"] not in core.machines(cfg):
        return None
    seen, now, wait = look(worker["machine"], cfg), time.time(), wait_seconds(cfg)
    # without a wait, it still has to last until the next look
    fresh = lambda sign: sign and now - sign[0] < max(wait, LOOK_EVERY * 2)
    later = f"{settings.get('wait', 3)} min after" if wait else "when"
    if settings.get("games", True) and fresh(seen["game"]):
        name = f" ({seen['game'][1]})" if seen["game"][1] else ""
        return f"A game{name} is running on {core.machines(cfg)[worker['machine']].get('name') or worker['machine']}; continues {later} it closes"
    sign = seen["apps"].get(worker.get("gpu_uuid"))
    if settings.get("apps", True) and fresh(sign):
        return f"Another app ({sign[1]}) is using this graphics card; continues {later} it's done"
    return None


def hold_worker(worker_id, cfg):
    reason = reason_for(worker_id, cfg)
    if reason:
        _holding[worker_id] = (time.time(), reason)
    else:
        _holding.pop(worker_id, None)
    return reason


def validate(section, cfg):
    wrong = [name for name in names(section) if not re.match(r"^[\w .+-]{1,40}$", name)]
    if wrong:
        raise ValueError(f"Smart pause: {wrong[0]!r} isn't a program name. Use names like blender, separated by commas.")
    section["names"] = ", ".join(names(section))


def api_smart_pause(query):
    """GET /api/smart-pause → what it is pausing now, and until when it's being ignored."""
    import macenc_core as core
    cfg = core.load_config()
    holding = [{"worker": worker_id, "name": core.worker_label(worker_id, cfg), "reason": reason}
               for worker_id, (at, reason) in sorted(_holding.items())
               if time.time() - at < 60 and (core.STATE / worker_id / "held").exists()]
    enabled = bool(cfg["smart_pause"].get("enabled"))
    return {"enabled": enabled, "holding": holding if enabled else [], "skip_until": skip_until() if enabled else 0}


def api_skip(body):
    """POST /api/smart-pause/skip {on} → "Encode anyway" for two hours, or stop doing that."""
    if body.get("on", True):
        skip_file().parent.mkdir(parents=True, exist_ok=True)
        skip_file().write_text(str(time.time() + SKIP_HOURS * 3600))
        return {"message": f"Encoding carries on in a few seconds. Smart pause is back in {SKIP_HOURS} hours."}
    skip_file().unlink(missing_ok=True)
    return {"message": "Smart pause is back on."}


def new_install(cfg):
    cfg["smart_pause"]["enabled"] = True


FEATURE = Feature(
    name="smart_pause", title="Smart pause",
    description=("Pause encoding while a game runs, or while another app (local AI, rendering) works the same graphics "
                 "card. The encode is frozen in place and carries on by itself. It keeps its graphics memory while it waits. "
                 "Works on this PC and on your other PCs."),
    settings="smart_pause", defaults={"enabled": False, "games": True, "apps": True, "wait": 3, "names": ""},
    fields=[
        {"key": "enabled", "type": "bool", "switch": True, "label": "Smart pause",
         "on": "On: encoding makes way for games and other apps.",
         "off": "Off: encoding carries on whatever else is running."},
        {"key": "games", "type": "bool", "label": "Pause while a game is running",
         "help": "Finds Steam games, games that use GameMode, Windows games and common emulators."},
        {"key": "apps", "type": "bool", "label": "Pause while another app works the same graphics card",
         "help": "For example a local AI answering at length or making pictures. A model that's only loaded doesn't count."},
        {"key": "wait", "type": "int", "label": "Carry on after (minutes)", "min": 0, "max": 60},
        {"key": "names", "type": "text", "label": "Also pause for these programs (optional)", "placeholder": "blender, resolve",
         "help": "Program names, separated by commas. Encoding pauses for as long as one of them is open."},
    ],
    settings_page="gpus", validate=validate,
    get={"/api/smart-pause": api_smart_pause}, post={"/api/smart-pause/skip": api_skip},
    hooks={"hold_worker": hold_worker, "new_install": new_install},
)
