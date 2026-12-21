#!/usr/bin/env python3
"""Audio-only shrinking (since 1.20.0, Settings → Encoding → "Shrink the audio of files whose video is
already small").

Some files already have small HEVC video, close to what macenc would make, so re-encoding the video
would gain nothing. But they can still carry huge lossless audio (TrueHD / DTS-HD MA, often 3–6 GB in a
film). For those, encode.sh copies the video untouched and only converts the audio, with the same
rules as a full encode (Settings → Audio: EAC3 5.1 640k / AAC 7.1 768k, unwanted languages dropped).
That takes minutes, needs no GPU and doesn't change the picture at all.

  worth_it(path, probe)   estimated bytes saved by converting just the audio (0 = not worth it)
  survey(progress)        check the files already judged "small" and remember which are worth it
                          (table audio_checked in macenc.db); run with the daily full rescan
  candidates()            files worth doing that aren't done or skipped yet, biggest saving first

Command line:  audio_shrink.py survey | list | check FILE
"""
import json, os, subprocess, sys, time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import macenc_core as core  # noqa: E402

LOSSLESS = ("truehd", "mlp", "dts", "flac", "alac", "pcm_")
# When a file doesn't say how big a lossless track is, assume a typical bitrate (kb/s)
TYPICAL_KBPS = {"truehd": 4000, "mlp": 4000, "dts": 3500, "flac": 2500, "alac": 2500, "pcm_": 4600}


def probe(path):
    try:
        result = subprocess.run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", path],
                                capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        return json.loads(result.stdout or "{}")
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return {}


def track_kbps(stream):
    """A track's bitrate: from the stream, or the BPS tag MKV files carry, or a typical value."""
    for value in (stream.get("bit_rate"), (stream.get("tags") or {}).get("BPS"), (stream.get("tags") or {}).get("BPS-eng")):
        try:
            if value and int(value) > 0:
                return int(value) / 1000
        except ValueError:
            pass
    codec = stream.get("codec_name", "")
    if codec == "dts" and "HD" not in (stream.get("profile") or ""):
        return 1509                                 # plain DTS (no "HD" in its profile) is 1.5 Mb/s at most
    return next((kbps for prefix, kbps in TYPICAL_KBPS.items() if codec.startswith(prefix)), 640)


def new_kbps(stream, audio_settings):
    """What a lossless track becomes, in kbps (the same rules as streams.py: core.lossless_conversion).
    A track that is kept, or turned into FLAC (lossless too, about the same size), saves nothing."""
    conversion = core.lossless_conversion(int(stream.get("channels", 2)), audio_settings)
    if not conversion or not conversion[1]:
        return track_kbps(stream)
    return int(conversion[1].rstrip("k"))


def worth_it(path, info=None, cfg=None):
    """Estimated bytes saved by an audio-only shrink, or 0 if it isn't worth doing.
    Only for HEVC video (the format macenc makes) with lossless audio that Settings → Audio converts."""
    cfg = core.config_for(path, cfg or core.load_config())     # a TV episode may have its own settings
    if not cfg["encode"].get("audio_only", True) or cfg["audio"]["lossless"] == "keep":
        return 0
    info = info or probe(path)
    streams = info.get("streams", [])
    video = next((stream for stream in streams if stream.get("codec_type") == "video"
                  and not stream.get("disposition", {}).get("attached_pic")), None)
    if not video or video.get("codec_name") != "hevc":
        return 0
    if any("dovi" in str(side_data).lower() for side_data in video.get("side_data_list", [])):
        return 0                                    # Dolby Vision files are left alone completely
    try:
        seconds = float(info.get("format", {}).get("duration") or 0)
        size = int(info.get("format", {}).get("size") or os.path.getsize(path))
    except (OSError, ValueError):
        return 0
    saved_kbps = sum(track_kbps(stream) - new_kbps(stream, cfg["audio"])
                     for stream in streams if stream.get("codec_type") == "audio"
                     and stream.get("codec_name", "").startswith(LOSSLESS))
    saved = int(max(0, saved_kbps) * 1000 / 8 * seconds)
    minimum = size * float(cfg["encode"].get("audio_only_min_saving", 5)) / 100
    return saved if saved > 0 and saved >= minimum else 0


def survey(progress=None):
    """Check every file judged "small" (not worth a video encode) that hasn't been checked for this
    since it last changed. The first run probes a few thousand files (about 10–20 minutes); after
    that only new and changed files are looked at. Returns (checked, worth_doing)."""
    cfg = core.load_config()
    report = progress or (lambda checked, total: None)
    with core.db() as con:
        small = con.execute("SELECT path, size, mtime FROM files WHERE verdict='small'").fetchall()
        known = {row[0]: (row[1], row[2]) for row in con.execute("SELECT path, size, mtime FROM audio_checked")}
    todo = [row for row in small if known.get(row[0]) != (row[1], row[2])]
    found = 0
    for position, (path, size, mtime) in enumerate(todo, 1):
        if not os.path.isfile(path):
            continue
        saving = worth_it(path, cfg=cfg)
        found += saving > 0
        with core.db() as con:
            con.execute("INSERT OR REPLACE INTO audio_checked VALUES(?,?,?,?,?)", (path, size, mtime, saving, time.time()))
        if position % 20 == 0:
            report(position, len(todo))
    report(len(todo), len(todo))
    return len(todo), found


def candidates():
    """Files to do: [{path, size, saving}], biggest estimated saving first."""
    done, skipped = core.read_done(), core.read_skipped()
    with core.db() as con:
        rows = con.execute("SELECT path, size, saving FROM audio_checked WHERE saving > 0 ORDER BY saving DESC").fetchall()
    result = []
    for path, size, saving in rows:
        if path in done or path in skipped:
            continue
        try:
            if os.path.getsize(path) != size:
                continue                            # changed since it was checked: the next survey looks again
        except OSError:
            continue
        result.append({"path": path, "size": size, "saving": saving})
    return result


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "survey":
        checked, found = survey(lambda done_count, total: print(f"  {done_count}/{total}", end="\r", flush=True))
        print(f"\nChecked {checked} files, {found} worth an audio-only shrink.")
    elif command == "list":
        for item in candidates():
            print(f"{item['saving'] / 1e9:6.1f} GB  {item['path']}")
    elif command == "check":
        print(worth_it(sys.argv[2]))
    else:
        print(__doc__)
