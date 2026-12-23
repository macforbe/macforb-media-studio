"""Encode preview (1.55.0): see what macenc *would* do with one file, before any GPU time.

GET /api/preflight?path=<file> answers read-only, from the same rules the worker uses:
  - the verdict (encode / audio-only / skip + why) comes from running check.py itself, so the
    preview can never drift from the encode decision;
  - the audio and subtitle plan mirrors streams.py (same keep/drop rules, same lossless
    conversions from macenc_core.lossless_conversion) — streams.py still makes the real encode;
  - the CQ and bitrate cap come from `macenc_core.py quality`, the same command encode.sh runs,
    so a per-title choice and animation handling are included.

Nothing is encoded, queued or changed. Music files get their own answer from the Music settings.
"""
import json, os, subprocess, sys

from macenc_features import Feature

PROBE_TIMEOUT = 120
CHECK_TIMEOUT = 130
LOSSLESS = ("truehd", "mlp", "dts", "flac", "alac", "pcm_")   # same list as streams.py
IMAGE_SUBS = ("hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "xsub")


def probe(path):
    """What ffprobe says about one file, or {} when it can't be read (same probe as reencode_check.py)."""
    try:
        output = subprocess.run(
            ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", path],
            capture_output=True, text=True, timeout=PROBE_TIMEOUT).stdout
        return json.loads(output) if output.strip() else {}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


def resolution_of(width):
    """The same words check.py uses (\"4K\", \"1080p\", \"720p\", \"SD\")."""
    return "4K" if width >= 3000 else "1080p" if width >= 1700 else "720p" if width >= 1100 else "SD"


def hdr_of(video):
    return "HDR" if video.get("color_transfer") in ("smpte2084", "arib-std-b67") else "SDR"


def video_stream(info):
    """The video stream that matters (an attached cover picture doesn't count)."""
    for stream in info.get("streams", []):
        if stream.get("codec_type") == "video" and not stream.get("disposition", {}).get("attached_pic"):
            return stream
    return None


def parse_check_output(text):
    """Turn one check.py line into a verdict dict: {\"verdict\": \"encode\"|\"audio-only\"|\"skip\"|\"unknown\", ...}."""
    line = next((line.strip() for line in (text or "").splitlines() if line.strip()), "")
    if line.startswith("SKIP\t"):
        return {"verdict": "skip", "reason": line.split("\t", 1)[1].strip() or "check.py skipped it"}
    parts = line.split("\t")
    if len(parts) == 4 and parts[0] == "AUDIO" and parts[1] in ("4K", "1080p", "720p", "SD"):
        try:
            return {"verdict": "audio-only", "resolution": parts[1], "hdr": parts[2], "bitrate_kbps": int(parts[3])}
        except ValueError:
            pass
    if len(parts) == 3 and parts[0] in ("4K", "1080p", "720p", "SD"):
        try:
            return {"verdict": "encode", "resolution": parts[0], "hdr": parts[1], "bitrate_kbps": int(parts[2])}
        except ValueError:
            pass
    return {"verdict": "unknown", "reason": "check.py gave an unexpected answer, so macenc can't say yet."}


def run_check(path):
    """The verdict from check.py itself (--audio-ok, exactly as encode.sh asks), or an honest unknown."""
    import macenc_core as core
    try:
        output = subprocess.run([sys.executable, "-I", str(core.APP / "check.py"), path, "--audio-ok"],
                                capture_output=True, text=True, timeout=CHECK_TIMEOUT).stdout
    except (OSError, subprocess.SubprocessError):
        return {"verdict": "unknown", "reason": "check.py could not run, so macenc can't say whether this file is worth encoding."}
    return parse_check_output(output)

def _lang(stream):
    import macenc_core as core
    return core.lang_code(stream.get("tags", {}).get("language", ""))


def _is_commentary(stream):
    return bool(stream.get("disposition", {}).get("comment")) or "commentary" in (stream.get("tags", {}).get("title") or "").lower()


def audio_plan(info, cfg):
    """Audio tracks macenc would keep, and what each becomes. Mirrors streams.py's keep rules."""
    import macenc_core as core
    audio_settings = cfg["audio"]
    wanted = {core.lang_code(language) for language in audio_settings["languages"]}
    audio = [stream for stream in info.get("streams", []) if stream.get("codec_type") == "audio"]
    original = _lang(audio[0]) if audio else ""
    has_wanted = any(_lang(stream) in wanted for stream in audio)
    keep_first = bool(audio) and (audio_settings["original"] == "always"
                                  or (audio_settings["original"] == "asian" and (original in core.ASIAN or not has_wanted)))

    def keep(stream, first):
        if _is_commentary(stream) and not audio_settings["commentary"]:
            return False
        return _lang(stream) in wanted or _lang(stream) in ("", "und") or (first and keep_first)

    def entry_for(stream):
        channels = int(stream.get("channels", 2) or 2)
        codec = stream.get("codec_name", "")
        entry = {"language": _lang(stream) or "untagged", "codec": codec, "channels": channels,
                 "action": "copy", "to": None, "bitrate": None}
        if codec.startswith(LOSSLESS):
            conversion = core.lossless_conversion(channels, audio_settings)
            if conversion:
                encoder, bitrate, _out_channels, title = conversion
                entry.update(action="convert", to=title, bitrate=bitrate, encoder=encoder)
        return entry

    kept, dropped = [], 0
    for position, stream in enumerate(audio):
        if keep(stream, position == 0):
            kept.append(entry_for(stream))
        else:
            dropped += 1
    if audio and not kept:                       # the first track is kept so a file never goes silent
        kept, dropped = [entry_for(audio[0])], len(audio) - 1
    extra_stereo = None
    if audio_settings.get("add_stereo") and kept and all(entry["channels"] > 2 for entry in kept):
        encoder, bitrate, title = core.extra_stereo_track(audio_settings)
        extra_stereo = {"to": title, "bitrate": bitrate, "encoder": encoder}
    return {"kept": kept, "dropped": dropped, "extra_stereo": extra_stereo}


def subtitle_plan(info, cfg):
    """Subtitle tracks macenc would keep. Mirrors streams.py's subtitle rules."""
    import macenc_core as core
    settings = cfg["subtitles"]
    wanted = {core.lang_code(language) for language in settings["languages"]}
    kept, dropped = [], 0
    for stream in info.get("streams", []):
        if stream.get("codec_type") != "subtitle":
            continue
        language = _lang(stream)
        keep = language in wanted or (settings["unknown"] and language in ("", "und"))
        disposition = stream.get("disposition", {})
        title = (stream.get("tags", {}).get("title") or "").lower()
        if settings["forced_only"] and not (disposition.get("forced") or any(k in title for k in ("forced", "foreign", "non-english", "non english"))):
            keep = False
        if not settings["sdh"] and (disposition.get("hearing_impaired") or "sdh" in title):
            keep = False
        if not settings["image"] and stream.get("codec_name") in IMAGE_SUBS:
            keep = False
        if keep:
            kept.append({"language": language or "untagged", "codec": stream.get("codec_name", "")})
        else:
            dropped += 1
    return {"kept": kept, "dropped": dropped}

def plan_from_probe(info, cfg):
    """The video/audio/subtitle plan for one file, from one ffprobe answer."""
    video = video_stream(info)
    return {
        "video": ({"codec": video.get("codec_name", ""), "width": video.get("width", 0),
                   "height": video.get("height", 0), "hdr": hdr_of(video)} if video else None),
        "audio": audio_plan(info, cfg),
        "subtitles": subtitle_plan(info, cfg),
    }


def quality_targets(path, resolution, hdr, cfg):
    """CQ and bitrate cap from `macenc_core.py quality` (the encode.sh command), with a core fallback."""
    import macenc_core as core
    try:
        output = subprocess.run(
            [sys.executable, "-I", str(core.APP / "macenc_core.py"), "quality", resolution,
             "1" if hdr == "HDR" else "0", "", path],
            capture_output=True, text=True, timeout=30).stdout.split()
        return {"cq": int(output[0]), "maxrate_kbps": int(output[1].rstrip("k")), "min_saving": int(output[2])}
    except Exception:
        cq, max_rate_mbps = core.quality(resolution, hdr == "HDR", cfg)
        return {"cq": cq, "maxrate_kbps": round(max_rate_mbps * 1000), "min_saving": int(cfg["encode"]["min_saving"])}


def music_preview(info, cfg):
    """What Settings → Music would do with this file: target format and the source audio streams."""
    import macenc_core as core
    try:
        bitrate, min_saving, container, encoder = core.music_preset(cfg)
        target = {"format": container, "bitrate": bitrate, "min_saving": min_saving, "encoder": encoder}
    except Exception:
        target = None
    source = [{"codec": stream.get("codec_name", ""), "channels": int(stream.get("channels", 2) or 2),
               "sample_rate": stream.get("sample_rate") or None}
              for stream in info.get("streams", []) if stream.get("codec_type") == "audio"]
    return {"target": target, "source_audio": source}


def api_preflight(query):
    """GET /api/preflight?path=<file> → what macenc would do with it. Read-only; logged-in only."""
    import macenc_core as core
    path = (query.get("path") or [""])[0].strip()
    if not path:
        raise ValueError("Choose a queued file, or type a file path first.")
    if not os.path.isfile(path):
        raise ValueError("That file was not found on this PC.")
    cfg = core.config_for(path)
    info = probe(path)
    try:
        duration = float(info.get("format", {}).get("duration") or 0) or None
    except (TypeError, ValueError):
        duration = None
    answer = {"file": path, "name": os.path.basename(path), "size_bytes": os.path.getsize(path),
              "kind": core.kind_of(path, cfg), "duration_seconds": duration}
    if answer["kind"] == "music":
        answer.update(verdict="music", music=music_preview(info, cfg))
        return answer
    verdict = run_check(path)
    answer.update(verdict=verdict.get("verdict", "unknown"), reason=verdict.get("reason"),
                  resolution=verdict.get("resolution"), hdr=verdict.get("hdr"),
                  bitrate_kbps=verdict.get("bitrate_kbps"))
    answer["targets"] = (quality_targets(path, verdict["resolution"], verdict["hdr"], cfg)
                         if verdict.get("verdict") in ("encode", "audio-only") else None)
    answer["quality_check"] = (dict(cfg["quality_check"]) if verdict.get("verdict") == "encode"
                               and cfg.get("quality_check", {}).get("enabled") else None)
    answer["av1_allowed"] = bool(cfg["encode"].get("av1", True))
    answer["plan"] = plan_from_probe(info, cfg) if info else None
    return answer


FEATURE = Feature(
    name="preflight", title="Encode preview",
    description="See what macenc would do with one file — encode, audio-only or skip, the CQ and "
                "bitrate cap, and which audio and subtitle tracks it would keep — before any GPU time is spent.",
    get={"/api/preflight": api_preflight},
    tab={"label": "Preview", "after": "stats"},
)

