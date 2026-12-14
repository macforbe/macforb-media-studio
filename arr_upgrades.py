#!/usr/bin/env python3
"""Stop Radarr upgrading a movie once macenc has a good-enough copy (Settings → Radarr).

Radarr keeps looking for a better copy of every monitored movie. After macenc has encoded the
file (or found it already small), a better download mostly costs another download and another
GPU encode for a picture that looks about the same, so we unmonitor the movie in Radarr when:
  - the file is 1080p with 7.1 audio, or 4K HDR with 7.1 audio, or
  - the movie came out on digital/disc more than "give_up_days" ago: a 7.1 copy probably isn't coming.
Unmonitoring only stops Radarr searching; nothing is deleted. To undo it, click the bookmark
icon on the movie in Radarr.

Runs after every quick scan (hourly). Usage: arr_upgrades.py [--dry-run]
  --dry-run  show what would be unmonitored, even when the setting is off; changes nothing
"""
import datetime, json, os, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import macenc_core as core  # noqa: E402
import arr_notify  # noqa: E402

FINISHED_SKIP_REASONS = ("already small", "saving <")   # macenc looked and the file is already about Balanced size


def file_details(path):
    """(resolution, is_hdr, audio_channels) of the file as it is on disk now."""
    result = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", path],
                            capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
    streams = json.loads(result.stdout or "{}").get("streams", [])
    video = next((stream for stream in streams if stream.get("codec_type") == "video"
                  and not stream.get("disposition", {}).get("attached_pic")), {})
    width = int(video.get("width", 0) or 0)
    resolution = "4K" if width >= 3000 else "1080p" if width >= 1700 else "720p or less"
    is_hdr = video.get("color_transfer", "") in ("smpte2084", "arib-std-b67")
    audio_channels = max((int(stream.get("channels", 0) or 0) for stream in streams
                          if stream.get("codec_type") == "audio"), default=0)
    return resolution, is_hdr, audio_channels


def finished_by_macenc(path, size, done, skipped, busy_paths):
    """True if macenc has nothing more to do with this exact file."""
    if path in busy_paths:                       # waiting in the queue or being encoded right now
        return False
    if path in done and done[path][1] == size:   # this is our own encode
        return True
    if skipped.get(path, "").startswith(FINISHED_SKIP_REASONS):
        return True
    # New downloads that check.py found already small are only written to the log, not to
    # skipped.tsv, so ask check.py again (one quick look, only for monitored movies)
    verdict = core.probe_verdict(path)
    return verdict[0] == "skip" and verdict[1].startswith(FINISHED_SKIP_REASONS)


def days_since_home_release(movie):
    """Days since the digital or disc release (cinema date if neither is known), or None."""
    for field in ("digitalRelease", "physicalRelease", "inCinemas"):
        if movie.get(field):
            released = datetime.datetime.fromisoformat(movie[field].replace("Z", "+00:00"))
            return (datetime.datetime.now(datetime.timezone.utc) - released).days
    return None


def good_enough_reason(movie, path, give_up_days):
    """Why this copy is good enough to stop upgrading, or None."""
    resolution, is_hdr, audio_channels = file_details(path)
    has_7_1 = audio_channels >= 8
    if resolution == "1080p" and has_7_1:
        return "1080p with 7.1 audio is good enough"
    if resolution == "4K" and is_hdr and has_7_1:
        return "4K HDR with 7.1 audio is good enough"
    days = days_since_home_release(movie)
    if days is not None and days > give_up_days:
        return f"out for {days} days, a better copy probably isn't coming ({resolution}, {audio_channels} audio channels)"
    return None


def stop_good_enough_upgrades(dry_run=False):
    """Unmonitor good-enough movies in Radarr. Returns plain-English messages."""
    cfg = core.load_config()
    settings = cfg["arr"]
    if not settings.get("stop_upgrades") and not dry_run:
        return []
    key, url = arr_notify.api_key(cfg, "radarr"), settings["radarr"]["url"]
    if not key or not url:
        return []
    done, skipped = core.read_done(), core.read_skipped()
    with core.db() as con:
        busy_paths = {item["file"] for item in core.queue_items(con)} | set(core.claimed_paths())
    give_up_days = int(settings.get("give_up_days") or 90)

    to_unmonitor, messages = [], []
    for movie in arr_notify.call(url, key, "movie"):
        movie_file = movie.get("movieFile") or {}
        if not movie.get("monitored") or not movie_file.get("path"):
            continue
        path = core.to_host(movie_file["path"])
        try:
            size = os.stat(path).st_size
        except OSError:
            continue                              # not on this PC (or the drive isn't mounted)
        if not core.in_watch_folders(path) or not finished_by_macenc(path, size, done, skipped, busy_paths):
            continue
        reason = good_enough_reason(movie, path, give_up_days)
        if reason:
            to_unmonitor.append(movie["id"])
            messages.append(f"Radarr: {'would stop' if dry_run else 'stopped'} upgrades for "
                            f"{movie.get('title')} ({movie.get('year')}): {reason}")
    if to_unmonitor and not dry_run:
        # the editor endpoint changes only "monitored", so nothing else about the movie can be lost
        request = arr_notify.urllib.request.Request(
            f"{url.rstrip('/')}/api/v3/movie/editor", method="PUT",
            data=json.dumps({"movieIds": to_unmonitor, "monitored": False}).encode(),
            headers={"X-Api-Key": key, "Content-Type": "application/json"})
        with arr_notify.urllib.request.urlopen(request, timeout=30):
            pass
        for message in messages:
            core.log_line(message)
    return messages


if __name__ == "__main__":
    results = stop_good_enough_upgrades(dry_run="--dry-run" in sys.argv)
    print("\n".join(results) if results else "Nothing to change.")
