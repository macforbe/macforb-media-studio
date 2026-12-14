#!/usr/bin/env python3
"""What macenc needs, and a live check of this PC (for the dashboard's Requirements page).

    python3 macenc_requirements.py      prints the checks
"""
import os
import platform
import shutil
import subprocess
import sys
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import macenc_core as core  # noqa: E402


def _run(cmd, timeout=10):
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return result.returncode, (result.stdout or "") + (result.stderr or "")
    except (OSError, subprocess.SubprocessError) as e:
        return 1, str(e)


def _reachable(url, timeout=3):
    try:
        urllib.request.urlopen(url, timeout=timeout)
        return True
    except urllib.error.HTTPError:
        return True          # it answered (e.g. 401 without a key): the server is there
    except Exception:
        return False


def _item(group, name, why, state, found="", install=None, **extra):
    """state: ok, missing (required), optional (not installed), warn, off (not set up), info.
    extra: toggle (an on/off switch shown on the page), advice (why we recommend it), steps (how to install), link."""
    return {"group": group, "name": name, "why": why, "state": state, "found": found, "install": install or {}, **extra}


def bazarr_status(cfg):
    """Is Bazarr there, and does it accept our API key? Returns "missing", "no key", "bad key" or "ok"."""
    bazarr = cfg.get("bazarr") or {}
    url = (bazarr.get("url") or "").rstrip("/")
    if not url or not _reachable(url):
        return "missing"
    if not bazarr.get("api_key"):
        return "no key"
    request = urllib.request.Request(url + "/api/system/status", headers={"X-API-KEY": bazarr["api_key"]})
    try:
        urllib.request.urlopen(request, timeout=5).read()
        return "ok"
    except Exception:
        return "bad key"


BAZARR_ADVICE = ("Recommended if you use subtitles. Bazarr downloads missing subtitles for everything in Radarr and Sonarr, "
                 "in the languages you choose, and Plex shows them. A re-encode replaces the video file, and subtitles are "
                 "matched to the exact file: with this switched on, macenc asks Bazarr to rescan and re-sync each title's "
                 "subtitles right after its encode, so they stay in time.")
BAZARR_STEPS = [
    "Easiest is Docker, next to Radarr and Sonarr (same Docker network if they run in Docker):",
    "docker run -d --name bazarr --restart unless-stopped -p 6767:6767 -e PUID=1000 -e PGID=1000 "
    "-v /path/to/bazarr-config:/config -v /path/to/movies:/movies -v /path/to/tv:/tv lscr.io/linuxserver/bazarr:latest",
    "Mount the movie and TV folders at the same paths Radarr and Sonarr see, so no path mapping is needed.",
    "Open http://this-pc:6767 → Settings → General: turn on a login (Forms). Then Settings → Radarr and Sonarr: "
    "add their address and API key; Settings → Languages: make a language profile; Settings → Providers: add one "
    "or more (OpenSubtitles.com needs a free account).",
    "Copy the API key from Bazarr → Settings → General into macenc Settings → Integrations → Bazarr, then switch it on here.",
]


def bazarr_item(cfg, group):
    """Bazarr's line on the Requirements page, with its on/off switch and install advice."""
    bazarr = cfg.get("bazarr") or {}
    status = bazarr_status(cfg)
    switched_on = bool(bazarr.get("enabled"))
    url = bazarr.get("url", "")
    if status == "missing":
        state = "warn" if switched_on else "optional"
        found = f"not found at {url}" + (" · switched on, but nothing answers" if switched_on else "")
    elif status == "no key":
        state, found = "warn", f"found at {url} · paste its API key in Settings → Integrations → Bazarr"
    elif status == "bad key":
        state, found = "warn", f"found at {url} · it refused the API key, check Settings → Integrations → Bazarr"
    else:
        state, found = ("ok", f"{url} · connected") if switched_on else ("off", f"{url} · installed, switched off")
    installed = status != "missing"
    return _item(group, "Bazarr (subtitles)", "Re-checks the subtitles of each re-encoded movie or episode.", state, found,
                 toggle={"setting": "bazarr", "on": switched_on, "can_turn_on": status == "ok"},
                 advice="" if installed else BAZARR_ADVICE, steps=[] if installed else BAZARR_STEPS,
                 link="https://wiki.bazarr.media/")


APT, DNF, PAC = "apt", "dnf", "pacman"


def checks(cfg=None):
    cfg = cfg or core.load_config()
    items = []
    required_group = "Required on this PC"
    # --- required ---
    python_version = sys.version_info
    items.append(_item(required_group, "Python 3.10 or newer", "Runs the dashboard, the queue and the scans (no extra Python packages needed).",
                     "ok" if python_version >= (3, 10) else "missing", platform.python_version(),
                     {APT: "sudo apt install python3", DNF: "sudo dnf install python3", PAC: "sudo pacman -S python"}))
    ffmpeg_path = shutil.which("ffmpeg")
    ffmpeg_version = _run(["ffmpeg", "-version"])[1].splitlines()[0].split(" Copyright")[0] if ffmpeg_path else ""
    items.append(_item(required_group, "FFmpeg (ffmpeg + ffprobe)", "Reads and re-encodes the video files.",
                     "ok" if ffmpeg_path and shutil.which("ffprobe") else "missing", ffmpeg_version,
                     {APT: "sudo apt install ffmpeg", DNF: "sudo dnf install ffmpeg  (from RPM Fusion)", PAC: "sudo pacman -S ffmpeg"}))
    nvenc = ffmpeg_path and "hevc_nvenc" in _run(["ffmpeg", "-hide_banner", "-encoders"])[1]
    items.append(_item(required_group, "FFmpeg with NVIDIA encoder (hevc_nvenc)", "The GPU encoder. Ubuntu, Debian, Fedora (RPM Fusion) and Arch builds include it.",
                     "ok" if nvenc else "missing", "hevc_nvenc found" if nvenc else ""))
    code, output = _run(["systemctl", "--user", "show-environment"])
    items.append(_item(required_group, "systemd (user services)", "Keeps the dashboard and each GPU worker running and restarts them after a reboot.",
                     "ok" if code == 0 else "missing", "running" if code == 0 else ""))
    tools = [tool for tool in ("bash", "flock", "timeout", "numfmt", "stat", "df", "nice") if not shutil.which(tool)]
    items.append(_item(required_group, "Standard Linux tools (bash, coreutils, util-linux)", "Used by the encode script. Present on every normal Linux install.",
                     "ok" if not tools else "missing", "all present" if not tools else "missing: " + ", ".join(tools),
                     {APT: "sudo apt install bash coreutils util-linux"}))
    temp_folder = cfg["paths"]["temp"]
    probe = temp_folder
    while probe and not os.path.exists(probe):
        probe = os.path.dirname(probe)
    try:
        free = shutil.disk_usage(probe or "/").free
    except OSError:
        free = 0
    items.append(_item(required_group, "About 60 GB free for temporary files", "Each GPU writes its encode here before it replaces the original (Settings → General).",
                     "ok" if free >= 60e9 else "warn", f"{temp_folder} · {free / 1e9:.0f} GB free"))
    # --- GPU ---
    gpu_group = "NVIDIA GPU"
    code, output = _run(["nvidia-smi", "--query-gpu=name,driver_version", "--format=csv,noheader"])
    gpus = [line.strip() for line in output.splitlines() if line.strip()] if code == 0 else []
    items.append(_item(gpu_group, "NVIDIA driver and a GPU with NVENC", "GTX 10-series or newer (HEVC 10-bit). Not needed here if all GPUs are on other machines.",
                     "ok" if gpus else "warn", "; ".join(gpu.replace(", ", " · driver ") for gpu in gpus),
                     {APT: "sudo ubuntu-drivers install   (Debian: sudo apt install nvidia-driver)",
                      DNF: "sudo dnf install akmod-nvidia  (RPM Fusion)", PAC: "sudo pacman -S nvidia"}))
    code, output = _run(["loginctl", "show-user", os.environ.get("USER", ""), "-p", "Linger"])
    items.append(_item(gpu_group, "Keep running when logged out (linger)", "Without it, encoding stops when you log out.",
                     "ok" if "Linger=yes" in output else "warn", "on" if "Linger=yes" in output else "off",
                     {"all": f"sudo loginctl enable-linger {os.environ.get('USER', 'youruser')}"}))
    # --- optional features ---
    optional_group = "Optional, for extra features"
    remote = [machine for machine in core.machines(cfg).values() if machine.get("type") == "ssh"]
    have_ssh = all(shutil.which(tool) for tool in ("ssh", "ssh-keygen", "ssh-copy-id"))
    items.append(_item(optional_group, "OpenSSH client", "GPUs on other machines (Settings → GPUs & machines).",
                     "ok" if have_ssh else ("missing" if remote else "optional"), "installed" if have_ssh else "",
                     {APT: "sudo apt install openssh-client", DNF: "sudo dnf install openssh-clients", PAC: "sudo pacman -S openssh"}))
    pdftotext_path = shutil.which("pdftotext")
    items.append(_item(optional_group, "pdftotext (Poppler)", "Lets the AI helper read electricity rate sheets that are PDFs.",
                     "ok" if pdftotext_path else "optional", "installed" if pdftotext_path else "",
                     {APT: "sudo apt install poppler-utils", DNF: "sudo dnf install poppler-utils", PAC: "sudo pacman -S poppler"}))
    # --- other software it works with ---
    other_software_group = "Other software it works with (each one optional)"
    for app, label, why in (("radarr", "Radarr", "Movies page, and telling Radarr about re-encoded movies."),
                            ("sonarr", "Sonarr", "TV Shows page, and telling Sonarr about re-encoded episodes.")):
        app_settings = cfg["arr"][app]
        import arr_notify
        key = arr_notify.api_key(cfg, app)
        state = "off" if not key else ("ok" if _reachable(app_settings["url"].rstrip("/") + "/ping") else "warn")
        items.append(_item(other_software_group, label, why, state, app_settings["url"] + (" · reachable" if state == "ok" else " · not reachable" if state == "warn" else "")))
    items.append(bazarr_item(cfg, other_software_group))
    plex = cfg["plex"]
    plex_state = "off" if not (plex["enabled"] and plex["token"]) else ("ok" if _reachable(plex["url"].rstrip("/") + "/identity") else "warn")
    items.append(_item(other_software_group, "Plex Media Server", "Rescans just the changed folder after each encode.", plex_state,
                     plex["url"] if plex_state != "off" else ""))
    ai_settings = cfg["ai"]
    ai_state = "off" if not ai_settings["enabled"] else ("ok" if _reachable(ai_settings["url"].rstrip("/") + "/v1/models") else "warn")
    items.append(_item(other_software_group, "AI server (llama.cpp, Ollama, LM Studio, vLLM or a cloud API)",
                     "The Ask AI tab. Any OpenAI-compatible server.", ai_state, ai_settings["url"] + (f" · {ai_settings['model']}" if ai_settings["model"] else "") if ai_state != "off" else ""))
    searxng_url = ai_settings.get("searxng") or ""
    searxng_state = "off" if not searxng_url else ("ok" if _reachable(searxng_url) else "warn")
    items.append(_item(other_software_group, "SearXNG", "Lets the AI helper search the web (e.g. electricity prices).", searxng_state, searxng_url))
    mail = cfg["mail"]
    items.append(_item(other_software_group, "A mail server (SMTP)", "The daily report email. Any provider that allows SMTP.",
                     "ok" if mail.get("enabled") and mail.get("host") else "off", mail.get("host", "") if mail.get("enabled") else ""))
    # --- other machines ---
    if remote:
        remote_machine_group = "On each other GPU machine"
        items.append(_item(remote_machine_group, "SSH server, NVIDIA driver, FFmpeg with hevc_nvenc, bash",
                         "macenc sends each file there over SSH, encodes on its GPU and copies the result back. "
                         "Use Test in Settings → GPUs & machines to check one.",
                         "info", ", ".join(remote_machine.get("name", "") for remote_machine in remote),
                         {APT: "sudo apt install openssh-server ffmpeg"}))
    return items


if __name__ == "__main__":
    mark = {"ok": "✓", "missing": "✗", "optional": "·", "warn": "!", "off": "–", "info": "i"}
    group = None
    for c in checks():
        if c["group"] != group:
            group = c["group"]
            print(f"\n{group}")
        print(f"  {mark[c['state']]} {c['name']}" + (f"  ({c['found']})" if c["found"] else ""))
