"""Re-encode detection (1.38.0): never spend GPU time encoding a file that is already an encode.

check.py's "already small" rule compares a file's TOTAL bitrate with a target (Settings → Encoding →
skip threshold). That catches genuinely small files, but not a previous macenc encode or a low-quality
remux that is still big enough to pass: its bitrate per pixel is what gives it away. This feature adds
that second opinion through the existing "exclude" hook (macenc_core.excluded() asks every feature),
so no other file changes.

Three signals, in order of how much they can be trusted:

1. An encoder name in the file's own metadata (x265, x264, HandBrake, macenc, a crf=/cq tag). A studio
   remux has none, so this only fires on files that name their encoder.
2. Bits per pixel of the video stream, measured with the stream's own width, height and frame rate.
   Below the "already encoded" line the file is flagged; between the two lines it is only warned about
   (ambiguous — a great encode and a poor remux overlap there); above, it passes.
3. Bytes per second of runtime, which never flags on its own but makes signal 2 confident.

Signals that can't be measured (no duration, no frame rate, a probe that failed) never flag anything:
macenc lets check.py decide instead of guessing.

Settings → Encoding → Re-encode detection chooses what happens: off, warn only (the reason is shown on
the title's page and in encode.log, the file is still encoded), or skip (off the waiting list).
"""
import json, os, re, subprocess

from macenc_features import Feature

# Bits per pixel (bitrate / (width x height x frames per second)). Below "encoded" = it's an encode;
# between the lines = ambiguous, warn only; above = a real source. The gaps are deliberate: a 4K at
# 0.04 bpp could be a good encode or a poor remux, so macenc says so instead of silently dropping it.
BPP_LINES = {
    "4K":    (0.030, 0.055),
    "1080p": (0.045, 0.080),
    "720p":  (0.060, 0.100),
    "SD":    (0.050, 0.090),
}
# Bytes per second of runtime that look small for the resolution (corroboration only, never alone).
BYTES_PER_SECOND = {"4K": 2_200_000, "1080p": 900_000, "720p": 400_000, "SD": 250_000}
# A file that names one of these in its metadata was made by an encoder, not downloaded as a source.
ENCODER_NAME = re.compile(r"x26[45]|x265|handbrake|macenc|\bcrf\s*[=:]|\bcq\s*[=:]|nvenc|svt-?av1|libaom", re.I)
# Codecs a source release uses; hevc/h264 alone prove nothing (studios ship both).
SOURCE_CODECS = {"av1", "vc-1", "mpeg2video", "mpeg4"}
MIN_SECONDS = 60                    # shorter than this: too little to judge, leave it alone
PROBE_TIMEOUT = 120


def probe(path):
    """What ffprobe says about one file, or {} when it can't be read. Kept small on purpose: this runs
    for every file macenc considers, in every process, so nothing else is fetched."""
    try:
        output = subprocess.run(
            ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", path],
            capture_output=True, text=True, timeout=PROBE_TIMEOUT).stdout
        return json.loads(output) if output.strip() else {}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


def resolution_of(width):
    """The same words check.py uses (\"4K\", \"1080p\", \"720p\", \"SD\"), so the lines above line up."""
    return "4K" if width >= 3000 else "1080p" if width >= 1700 else "720p" if width >= 1100 else "SD"


def video_stream(info):
    """The video stream that matters (an attached cover picture doesn't count)."""
    for stream in info.get("streams", []):
        if stream.get("codec_type") == "video" and not stream.get("disposition", {}).get("attached_pic"):
            return stream
    return None


def encoder_mentioned(info):
    """The encoder name the file itself carries (its tags), or \"\". This is the strongest signal:
    a studio remux names no encoder, an encode usually does."""
    for holder in (info.get("format", {}), *(info.get("streams") or [])):
        tags = holder.get("tags") or {}
        for key, value in tags.items():
            if str(key).lower() in ("encoder", "encode_settings", "writing_library", "comment", "description"):
                if ENCODER_NAME.search(str(value or "")):
                    return str(value).strip()[:80]
    return ""


def bits_per_pixel(stream, info):
    """Bits per pixel of the video stream, using the stream's own size and frame rate. None when the
    frame rate or size can't be read (then there is nothing to judge)."""
    width, height = int(stream.get("width") or 0), int(stream.get("height") or 0)
    if not width or not height:
        return None
    rate = str(stream.get("avg_frame_rate") or stream.get("frame_rate") or "0/0")
    try:
        top, bottom = (float(part) for part in rate.split("/"))
        frames_per_second = top / bottom if bottom else top
    except ValueError:
        return None
    if frames_per_second <= 0:
        return None
    bitrate = int(info.get("format", {}).get("bit_rate") or 0)
    if bitrate <= 0:
        return None
    return bitrate / (width * height * frames_per_second)


def bytes_per_second(info):
    """File size over its runtime, for the weak third signal. None when either is missing."""
    try:
        size = int(info.get("format", {}).get("size") or 0)
        seconds = float(info.get("format", {}).get("duration") or 0)
    except (TypeError, ValueError):
        return None
    return size / seconds if size and seconds >= MIN_SECONDS else None


def judge(path):
    """(reason, confident) for one file, or (None, False) when there is nothing to say.
    reason is plain English for the dashboard and encode.log; confident means both the bitrate-per-pixel
    and the size-per-second signals agree, so skipping is safe."""
    info = probe(path)
    stream = video_stream(info)
    if not stream:
        return None, False
    width = int(stream.get("width") or 0)
    seconds = 0.0
    try:
        seconds = float(info.get("format", {}).get("duration") or 0)
    except (TypeError, ValueError):
        pass
    if seconds and seconds < MIN_SECONDS:
        return None, False                          # too short to judge

    resolution = resolution_of(width)
    named = encoder_mentioned(info)
    bpp = bits_per_pixel(stream, info)
    small_for_its_length = (bytes_per_second(info) or 0) < BYTES_PER_SECOND.get(resolution, 0)
    low, unclear = BPP_LINES[resolution]

    if named and (bpp is None or bpp < unclear):
        # It names its encoder and its picture data rate is not generous: this is an encode.
        return f"already encoded ({named}, {bpp:.3f} bits/pixel)" if bpp else f"already encoded ({named})", True
    if bpp is None:
        return None, False                          # nothing measurable: let check.py decide
    if bpp < low:
        return (f"looks already encoded ({bpp:.3f} bits/pixel for {resolution}"
                + (", small for its length)" if small_for_its_length else ")")), True
    if bpp < unclear:
        return (f"may already be encoded ({bpp:.3f} bits/pixel for {resolution}; "
                f"a source is usually over {unclear:.3f})"), False
    return None, False


def exclude(path, cfg):
    """The \"exclude\" hook: why this file should not be encoded, or None. Called by macenc_core.excluded()
    for the waiting list and the queue, so a reason here is what encode.log and the title's page show."""
    settings = cfg.get("reencode_check") or {}
    mode = settings.get("mode", "warn")
    if mode == "off":
        return None
    reason, confident = judge(path)
    if not reason:
        return None
    if mode == "skip" and confident:
        return reason
    import macenc_core as core
    core.log_line(f"re-encode check: {reason} — {path}")     # warn only: say so, encode anyway
    return None


FEATURE = Feature(
    name="reencode_check", title="Re-encode detection",
    description=("Warn about (or skip) files that look like they were already encoded, so GPU time isn't "
                 "spent twice on them. Judged by the file's own metadata and its bitrate per pixel — never "
                 "by its name alone. Files macenc can't measure are left to the normal rules."),
    settings="reencode_check", defaults={"mode": "warn"},
    fields=[
        {"key": "mode", "label": "What to do", "type": "select",
         "options": [["warn", "Warn only (shown on the title's page and in encode.log)"],
                     ["skip", "Skip confident matches (leave the rest to warn only)"],
                     ["off", "Off"]],
         "help": "\"Skip\" only drops a file when two signals agree (its bitrate per pixel is low for the "
                 "resolution AND it is small for its length, or it names its encoder). Everything in the "
                 "grey zone is only reported, never skipped."},
    ],
    settings_page="encoding",
    hooks={"exclude": exclude},
)