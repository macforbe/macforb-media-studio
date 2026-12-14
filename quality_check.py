#!/usr/bin/env python3
"""Automatic quality score for a finished encode (since 1.20.0, Settings → Encoding → Quality check).

Before the original is replaced, encode.sh calls this to compare a short sample from the middle of
the new file with the same moment in the original:
  - VMAF (0-100, what streaming services use) if this PC's ffmpeg has the libvmaf filter;
  - otherwise SSIM (0-1, structural similarity). The ffmpeg on this PC has no libvmaf, so SSIM is used.
4K samples are compared at 1920 wide, which is quicker and is what both scores are tuned for.
A 30-second 4K sample takes about 25 s of CPU time on the Ryzen 7 2700.

Prints "METHOD SCORE LOW KEEP": LOW = 1 if under the threshold in Settings, KEEP = "encode" or
"original" (Settings → if the score is low: flag it, or keep the original). Prints nothing when the
check is switched off. The result is saved in macenc.db (table quality_scores) for the dashboard.

Usage: quality_check.py NEW_FILE ORIGINAL [FINAL_PATH]
"""
import os, re, subprocess, sys, time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import macenc_core as core  # noqa: E402


def has_vmaf():
    try:
        filters = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True, timeout=20).stdout
        return bool(re.search(r"\slibvmaf\s", filters))
    except (OSError, subprocess.TimeoutExpired):
        return False


def score(new_file, original, seconds=30):
    """("vmaf" or "ssim", score) for a sample from the middle, or (method, None) if it couldn't be measured."""
    method = "vmaf" if has_vmaf() else "ssim"
    length = core.video_length(original) or 0
    start = max(0, int(length / 2) - seconds // 2)
    scale = "scale='min(1920,iw)':-2:flags=bicubic"
    compare = "libvmaf=n_threads=8" if method == "vmaf" else "ssim"
    # [0] = the new file (what is being judged), [1] = the original (the reference)
    graph = (f"[0:v:0]setpts=PTS-STARTPTS,{scale},format=yuv420p10le[new];"
             f"[1:v:0]setpts=PTS-STARTPTS,{scale},format=yuv420p10le[original];[new][original]{compare}")
    command = ["nice", "-n", "15", "ffmpeg", "-hide_banner", "-nostdin", "-v", "info",
               "-ss", str(start), "-t", str(seconds), "-i", new_file,
               "-ss", str(start), "-t", str(seconds), "-i", original,
               "-lavfi", graph, "-f", "null", "-"]
    try:
        output = subprocess.run(command, capture_output=True, text=True, timeout=1800, stdin=subprocess.DEVNULL).stderr
    except (OSError, subprocess.TimeoutExpired):
        return method, None
    found = (re.search(r"VMAF score[:=]\s*([\d.]+)", output) if method == "vmaf"
             else re.search(r"SSIM .*All:([\d.]+)", output))
    return method, float(found.group(1)) if found else None


def main():
    new_file, original = sys.argv[1], sys.argv[2]
    final_path = sys.argv[3] if len(sys.argv) > 3 else original
    settings = core.load_config()["quality_check"]
    if not settings.get("enabled", True):
        return                                    # switched off: print nothing
    method, value = score(new_file, original, int(settings.get("seconds", 30)))
    if value is None:
        print(f"{method} - 0 encode")
        return
    minimum = float(settings["min_vmaf"] if method == "vmaf" else settings["min_ssim"])
    low = value < minimum
    kept = "original" if low and settings.get("on_low") == "keep_original" else "encode"
    with core.db() as con:
        con.execute("INSERT OR REPLACE INTO quality_scores VALUES(?,?,?,?,?,?)",
                    (final_path, method, value, int(low), kept, time.time()))
    print(f"{method} {value:.4f} {int(low)} {kept}")


if __name__ == "__main__":
    main()
