#!/usr/bin/env python3
"""Pauses a GPU's encode for a while, and continues it afterwards (since 1.20.0). Run every 15 s by
the web service (macenc-web.service), with the GPU readings it already collects for the dashboard.

Two reasons to pause a worker:
  heat  its GPU reached "pause at" (Settings → Encoding → GPU temperature); it continues once the GPU
        has cooled to "resume at". (This PC's 2080 Ti has a dead fan and runs at 83-86 °C.)
  plex  Plex is transcoding a stream on the same GPU (Settings → Plex → give way); the encode
        continues when the stream ends, so the person watching gets the GPU.
  hook  a feature's "hold_worker" hook gives a reason (1.32.0), like quiet hours (features/gpu_schedule.py)
        or a game (features/smart_pause.py).

When a GPU is paused for heat, and when it continues, every feature's "heat" hook is called (1.26.0;
features/alerts.py sends an email and/or a webhook message, at most once an hour per GPU).

A paused encode is frozen in place (the same as `mediaenc pause`): nothing is lost, it just waits.
The reason is kept in state/<worker>/held, so the guard only continues encodes that it paused itself,
never one you paused on purpose.
"""
import os, subprocess, sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import macenc_core as core  # noqa: E402

MEDIAENC = str(core.APP / "mediaenc")


def systemctl(*args):
    return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True).stdout.strip()


def is_paused(unit):
    pid = systemctl("show", "-p", "MainPID", "--value", unit)
    try:
        return open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[0] == "T"
    except (OSError, IndexError):
        return False


def plex_transcode_gpus():
    """UUIDs of this PC's GPUs on which a Plex transcode is running right now."""
    try:
        output = subprocess.run(["nvidia-smi", "--query-compute-apps=gpu_uuid,process_name", "--format=csv,noheader"],
                                capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return set()
    return {line.split(",")[0].strip() for line in output.splitlines() if "plex transcoder" in line.lower()}


def reasons_to_hold(worker_id, gpu, held_before, cfg, plex_gpus):
    """Why this worker should be paused now: a list of plain-English reasons (empty = run)."""
    reasons = []
    heat = cfg["heat"]
    temperature = gpu.get("temp") if gpu else None
    if heat.get("enabled", True) and temperature is not None:
        was_hot = "too hot" in held_before
        limit = float(heat["resume_at"]) if was_hot else float(heat["pause_at"])
        # once paused for heat, stay paused until the GPU is down to "resume at"
        if (was_hot and temperature > limit) or (not was_hot and temperature >= limit):
            reasons.append(f"GPU too hot ({temperature:.0f} °C); continues at {float(heat['resume_at']):.0f} °C")
    if cfg["plex"].get("give_way", True) and gpu and gpu.get("uuid") in plex_gpus:
        reasons.append("Plex is transcoding a stream on this GPU; continues when it ends")
    import macenc_features                     # features' own reasons (1.32.0), like quiet hours (features/gpu_schedule.py)
    for feature_name, reason in macenc_features.run_hook("hold_worker", worker_id, cfg):
        if reason and isinstance(reason, str) and not reason.startswith(f"{feature_name}: "):
            reasons.append(reason)
    return reasons


def tick(gpu_of_worker):
    """gpu_of_worker: {worker id: the GPU reading the dashboard shows for it (temp, uuid), or None}.
    Returns log messages for what changed."""
    cfg = core.load_config()
    plex_gpus = plex_transcode_gpus() if cfg["plex"].get("give_way", True) else set()
    messages = []
    for worker_id, worker in core.workers(cfg).items():
        state_folder = core.STATE / worker_id
        held_file = state_folder / "held"
        held_before = held_file.read_text().strip() if held_file.exists() else ""
        unit = worker["unit"]
        if systemctl("is-active", unit) != "active":
            held_file.unlink(missing_ok=True)          # stopped: nothing to continue later
            continue
        encoding = (state_folder / "current.tsv").exists() and not (state_folder / "idle").exists()
        reasons = reasons_to_hold(worker_id, gpu_of_worker.get(worker_id), held_before, cfg, plex_gpus)
        paused = is_paused(unit)
        hot_before = "too hot" in held_before
        hot_now = any("too hot" in reason for reason in reasons)
        temperature = (gpu_of_worker.get(worker_id) or {}).get("temp")
        if reasons and (held_before or encoding):
            if paused and not held_before:
                continue                               # you paused it yourself: leave it to you
            if not paused:
                subprocess.run([MEDIAENC, "pause", worker_id], capture_output=True, timeout=60)
                messages.append(f"[{worker_id}] paused: {reasons[0]}")
            held_file.write_text("; ".join(reasons) + "\n")
            if hot_now and not hot_before:
                messages += heat_event("paused", worker_id, temperature, cfg)
            elif hot_before and not hot_now:
                messages += heat_event("resumed", worker_id, temperature, cfg)
        elif held_before and not reasons:
            if paused:
                subprocess.run([MEDIAENC, "resume", worker_id], capture_output=True, timeout=60)
                messages.append(f"[{worker_id}] continuing (was paused: {held_before.split(';')[0]})")
            held_file.unlink(missing_ok=True)
            if hot_before:
                messages += heat_event("resumed", worker_id, temperature, cfg)
    return messages


def heat_event(event, worker_id, temperature, cfg):
    """Tell every feature with a "heat" hook (features/alerts.py sends the mail/webhook). Returns log lines."""
    import macenc_features
    lines = []
    for feature_name, result in macenc_features.run_hook("heat", event, worker_id, temperature, cfg):
        lines += [result] if isinstance(result, str) else list(result or [])
    return lines
