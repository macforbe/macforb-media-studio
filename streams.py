#!/usr/bin/env python3
"""Print ffmpeg stream-mapping/audio args (one per line) for encode.sh.

Choices come from config.json (Settings → Encoding → Movies or TV: Audio / Subtitles; a TV episode
uses the TV settings when TV has its own, 1.45.0):
  - video: first real video stream (cover art skipped)
  - audio: languages you keep + tracks with no language tag; the film's original-language
           (first) track: for Asian originals (anime...), always, or never. If nothing would be
           kept, the first track is kept so a file never ends up silent.
           Lossless (TrueHD, DTS, FLAC, PCM...): "convert" 6.1/7.1 -> AAC 7.1 768k, 5.1 -> EAC3 640k,
           stereo -> AAC 256k; "small" 7.1/5.1 -> EAC3 5.1 448k, stereo -> AAC 192k; "keep" copies them;
           "custom" uses your own format and bitrate per layout (core.lossless_conversion, 1.45.0).
           Already-lossy tracks (AAC/AC3/EAC3/Opus) are copied untouched.
           Commentary tracks are dropped unless you keep them.
           Optionally adds a stereo track (from the main track) when only surround is kept: AAC 192k
           unless Settings → Audio picks another format/bitrate for it.
  - subtitles: languages you keep (+ untagged), optionally only forced ones, without SDH,
           without picture-based (PGS/VobSub) ones.
  - attachments (fonts for styled subs): kept for mkv
"""
import json, os, subprocess, sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import macenc_core as core  # noqa: E402

source_file, output_ext = sys.argv[1], sys.argv[2]
info = json.loads(subprocess.run(
    ["ffprobe", "-v", "error", "-show_streams", "-of", "json", source_file],
    capture_output=True, text=True, check=True).stdout)
cfg = core.config_for(source_file)
audio_settings, subtitle_settings = cfg["audio"], cfg["subtitles"]
A_LANGS = {core.lang_code(language) for language in audio_settings["languages"]}
S_LANGS = {core.lang_code(language) for language in subtitle_settings["languages"]}
LOSSLESS = ("truehd", "mlp", "dts", "flac", "alac", "pcm_")
IMAGE_SUBS = ("hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "xsub")


def lang(stream):
    return core.lang_code(stream.get("tags", {}).get("language", ""))


def title(stream):
    return (stream.get("tags", {}).get("title") or "").lower()


def is_commentary(stream):
    return bool(stream.get("disposition", {}).get("comment")) or "commentary" in title(stream)


streams = info["streams"]
audio = [stream for stream in streams if stream.get("codec_type") == "audio"]
orig = lang(audio[0]) if audio else ""
has_wanted = any(lang(stream) in A_LANGS for stream in audio)
keep_first = bool(audio) and (audio_settings["original"] == "always" or
                              (audio_settings["original"] == "asian" and (orig in core.ASIAN or not has_wanted)))


def keep_audio(stream, first):
    if is_commentary(stream) and not audio_settings["commentary"]:
        return False
    return lang(stream) in A_LANGS or lang(stream) in ("", "und") or (first and keep_first)


kept_audio = [stream for position, stream in enumerate(audio) if keep_audio(stream, position == 0)]
if audio and not kept_audio:
    kept_audio = [audio[0]]          # never make a silent file
kept_ids = {stream["index"] for stream in kept_audio}
# optional extra stereo AAC track (made from the main track) when only surround audio is kept
stereo_from = None
if audio_settings.get("add_stereo") and kept_audio and all(int(stream.get("channels", 2)) > 2 for stream in kept_audio):
    stereo_from = kept_audio[0]

args, out_a, out_s, video_done = [], 0, 0, False
for stream in streams:
    stream_index, stream_type = stream["index"], stream.get("codec_type")
    if stream_type == "video":
        if not video_done and not stream.get("disposition", {}).get("attached_pic"):
            args += ["-map", f"0:{stream_index}"]; video_done = True
    elif stream_type == "audio" and stream_index in kept_ids:
        args += ["-map", f"0:{stream_index}"]
        codec, channels = stream.get("codec_name", ""), int(stream.get("channels", 2))
        conversion = core.lossless_conversion(channels, audio_settings) if codec.startswith(LOSSLESS) else None
        if conversion:
            encoder, bitrate, out_channels, new_title = conversion
            args += [f"-c:a:{out_a}", encoder]
            if bitrate:
                args += [f"-b:a:{out_a}", bitrate]
            if out_channels:
                args += [f"-ac:a:{out_a}", out_channels]
            if encoder == "libopus" and int(out_channels or channels) > 2:
                args += [f"-mapping_family:a:{out_a}", "1"]     # Opus surround: the standard channel order
            # the old name ("DTS-HD MA / 7.1 ...") would now be wrong: name it after what it became
            args += [f"-metadata:s:a:{out_a}", f"title={new_title}"]
        out_a += 1
        if stereo_from is not None and stream_index == kept_audio[-1]["index"]:   # right after the last audio track
            stereo_encoder, stereo_bitrate, stereo_title = core.extra_stereo_track(audio_settings)
            args += ["-map", f"0:{stereo_from['index']}", f"-c:a:{out_a}", stereo_encoder, f"-b:a:{out_a}", stereo_bitrate,
                     f"-ac:a:{out_a}", "2", f"-disposition:a:{out_a}", "0",
                     f"-metadata:s:a:{out_a}", f"title={stereo_title}"]
            out_a += 1
    elif stream_type == "subtitle":
        disposition, language = stream.get("disposition", {}), lang(stream)
        wanted = language in S_LANGS or (subtitle_settings["unknown"] and language in ("", "und"))
        forced = disposition.get("forced") or any(k in title(stream) for k in ("forced", "foreign", "non-english", "non english"))
        if subtitle_settings["forced_only"] and not forced:
            wanted = False
        if not subtitle_settings["sdh"] and (disposition.get("hearing_impaired") or "sdh" in title(stream)):
            wanted = False
        if not subtitle_settings["image"] and stream.get("codec_name") in IMAGE_SUBS:
            wanted = False
        if wanted and (output_ext == "mkv" or stream.get("codec_name") in ("mov_text", "subrip", "ass", "ssa", "text")):
            args += ["-map", f"0:{stream_index}"]
            if output_ext == "mkv" and stream.get("codec_name") == "mov_text":
                args += [f"-c:s:{out_s}", "srt"]     # MKV can't hold mp4 text subs
            out_s += 1
    elif stream_type == "attachment" and output_ext == "mkv":
        args += ["-map", f"0:{stream_index}"]

print("\n".join(args))
