#!/usr/bin/env python3
"""
Encode report: a plain-text list of every re-encoded file, showing
  - when it was encoded and which graphics card did it
  - the size before and after
  - the video and audio format before and after

The report is written to report.txt (read it with: mediaenc report,
or: mediaenc report).

Where the information comes from:
  done.tsv               every replaced file, with its old and new size
  encode.log             when each file finished, and which worker / GPU
  originals.tsv          details of each original, saved just before it is replaced
  library-encodings.tsv  the library scan from 2026-12-08: original video details for
                         files encoded before originals.tsv existed (no audio formats)
  encoded-details.tsv    cached details of each new file, so they are only read once

Commands:
  media_report.py describe <file>   show the video/audio summary of one file
  media_report.py remember <file>   save an original's details (run before replacing it)
  media_report.py snapshot          save details of every original still waiting to be encoded
  media_report.py build             write report.txt
"""
import glob
import json
import os
import re
import subprocess
import sys
import time

APP_FOLDER = os.path.dirname(os.path.realpath(__file__))     # the program folder
sys.path.insert(0, APP_FOLDER)
import macenc_core  # noqa: E402
DATA_FOLDER = str(macenc_core.DATA)                         # settings and data (macenc_core.find_data_folder)
QUEUE_FOLDER = f"{DATA_FOLDER}/queue"
REPORT_FILE = f"{DATA_FOLDER}/report.txt"

def _card_names():
    """Worker id -> GPU name, from config.json (Settings → Machines & GPUs)."""
    try:
        sys.path.insert(0, APP_FOLDER)
        import macenc_core
        return {w: v.get("gpu_name") or w for w, v in macenc_core.workers().items()}
    except Exception:
        return {}


CARD_NAMES = _card_names()

FRIENDLY_VIDEO_CODECS = {"hevc": "HEVC", "h264": "H.264", "av1": "AV1", "mpeg2video": "MPEG-2",
                         "vc1": "VC-1", "mpeg4": "MPEG-4", "vp9": "VP9"}
FRIENDLY_AUDIO_CODECS = {"truehd": "TrueHD", "eac3": "EAC3", "ac3": "AC3", "aac": "AAC", "dts": "DTS",
                         "flac": "FLAC", "opus": "Opus", "mp3": "MP3", "alac": "ALAC", "vorbis": "Vorbis"}


def read_tab_separated_lines(file_path):
    """Return the rows of a tab-separated file as lists (empty list if the file is missing)."""
    try:
        with open(file_path) as file:
            return [line.rstrip("\n").split("\t") for line in file if line.strip()]
    except FileNotFoundError:
        return []


def gigabytes(byte_count):
    return f"{int(byte_count) / 1e9:.1f} GB"


class MediaFileDetails:
    """The video and audio format of one media file, read with ffprobe."""

    def __init__(self, video_summary, audio_summary):
        self.video_summary = video_summary
        self.audio_summary = audio_summary

    @classmethod
    def read_from_file(cls, file_path):
        ffprobe_result = subprocess.run(
            ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", file_path],
            capture_output=True, text=True, timeout=120)
        file_information = json.loads(ffprobe_result.stdout or "{}")
        all_streams = file_information.get("streams", [])
        overall_bitrate = file_information.get("format", {}).get("bit_rate")
        video_streams = [stream for stream in all_streams if stream.get("codec_type") == "video"
                         and not stream.get("disposition", {}).get("attached_pic")]   # skip cover art
        audio_streams = [stream for stream in all_streams if stream.get("codec_type") == "audio"]
        video_summary = cls.describe_video(video_streams[0], overall_bitrate) if video_streams else "no video"
        audio_summary = ", ".join(cls.describe_audio(stream) for stream in audio_streams) or "no audio"
        return cls(video_summary, audio_summary)

    @staticmethod
    def describe_video(video_stream, overall_bitrate):
        codec = FRIENDLY_VIDEO_CODECS.get(video_stream.get("codec_name"), video_stream.get("codec_name", "?"))
        resolution = f"{video_stream.get('width')}x{video_stream.get('height')}"
        pixel_format = video_stream.get("pix_fmt", "")
        bit_depth = "12-bit" if "12" in pixel_format else "10-bit" if "10" in pixel_format else "8-bit"
        side_data = json.dumps(video_stream.get("side_data_list", [])).lower()
        transfer = video_stream.get("color_transfer", "")
        if "dovi" in side_data:
            dynamic_range = "Dolby Vision"
        elif transfer == "smpte2084":
            dynamic_range = "HDR10"
        elif transfer == "arib-std-b67":
            dynamic_range = "HLG"
        else:
            dynamic_range = "SDR"
        description = f"{codec} {resolution} {bit_depth} {dynamic_range}"
        # Only the whole-file bitrate is trustworthy: MKV per-stream bitrate tags are
        # copied over from the original and would be wrong for the new file.
        if overall_bitrate:
            description += f", file {int(overall_bitrate) / 1e6:.1f} Mb/s"
        return description

    @staticmethod
    def describe_audio(audio_stream):
        codec_name = audio_stream.get("codec_name", "?")
        codec_profile = audio_stream.get("profile") or ""
        friendly_name = FRIENDLY_AUDIO_CODECS.get(codec_name, codec_name)
        if codec_name.startswith("pcm_"):
            friendly_name = "PCM"
        elif codec_name == "dts" and "MA" in codec_profile:
            friendly_name = "DTS-HD MA"
        elif codec_name == "dts" and "X" in codec_profile:
            friendly_name = "DTS:X"
        if "Atmos" in codec_profile:
            friendly_name += " Atmos"
        channels = (audio_stream.get("channel_layout") or f"{audio_stream.get('channels', '?')}ch").split("(")[0]
        language = audio_stream.get("tags", {}).get("language", "und")
        description = f"{friendly_name} {channels} {language}"
        if audio_stream.get("bit_rate"):        # measured by ffprobe (not a copied tag)
            description += f" {int(audio_stream['bit_rate']) // 1000}k"
        return description


class DetailsStore:
    """A tab-separated file of file details: path, size, date saved, video, audio."""

    def __init__(self, file_path):
        self.file_path = file_path
        self.details_by_path = {}
        for row in read_tab_separated_lines(file_path):
            if len(row) >= 5:
                self.details_by_path[row[0]] = MediaFileDetails(row[3], row[4])

    def has(self, media_path):
        return media_path in self.details_by_path

    def get(self, media_path):
        return self.details_by_path.get(media_path)

    def save(self, media_path):
        """Read a file's details and add them to the store (skips files already saved)."""
        if self.has(media_path):
            return self.get(media_path)
        try:
            details = MediaFileDetails.read_from_file(media_path)
            size_in_bytes = os.path.getsize(media_path)
        except Exception:
            return None
        with open(self.file_path, "a") as file:
            file.write(f"{media_path}\t{size_in_bytes}\t{time.strftime('%F %T')}\t"
                       f"{details.video_summary}\t{details.audio_summary}\n")
        self.details_by_path[media_path] = details
        return details


class LibraryScan:
    """The library scan from before the encoding started: original video details only."""

    def __init__(self, file_path):
        self.video_by_path = {}
        for row in read_tab_separated_lines(file_path)[1:]:      # first line is the header
            size, codec, profile, resolution, pixel_format, hdr, duration, bitrate_kbps, audio_track_count, path = row[:10]
            codec = FRIENDLY_VIDEO_CODECS.get(codec, codec)
            bit_depth = "10-bit" if "10" in pixel_format else "8-bit" if pixel_format else ""
            dynamic_range = hdr or "SDR"
            summary = " ".join(part for part in (codec, resolution, bit_depth, dynamic_range) if part)
            summary += f", file {int(bitrate_kbps) / 1000:.1f} Mb/s" if bitrate_kbps.isdigit() else ""
            self.video_by_path[path] = (summary, audio_track_count)

    def original_details(self, media_path, original_was_hdr=None):
        """Look up by path, also trying the original extension (non-MKV files became .mkv).
        The scan left the HDR column blank for some HDR files, so the encoder's own
        HDR check (from encode.log) is used to fill that in."""
        base_path = os.path.splitext(media_path)[0]
        for path, (video_summary, audio_track_count) in self.video_by_path.items():
            if path == media_path or os.path.splitext(path)[0] == base_path:
                if original_was_hdr is not None and not any(word in video_summary for word in ("HDR", "DV", "HLG")):
                    video_summary = video_summary.replace(" SDR", " HDR" if original_was_hdr else " SDR")
                audio_summary = f"not recorded ({audio_track_count} track(s); original replaced before tracking began)"
                return MediaFileDetails(video_summary, audio_summary)
        return None


class EncodeLog:
    """Reads encode.log to find when each file finished and which card encoded it."""

    LINE_PATTERN = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d):\d\d (?:\[(\w+)\] )?(ENCODE \[[^\]]*\] |DONE )(.*)$")

    def __init__(self, file_path):
        self.finish_by_path = {}          # path -> (date and time, card name)
        self.hdr_by_path = {}             # path -> True/False, from "ENCODE [4K hdr=1 ...]"
        file_being_encoded_by_worker = {}
        with open(file_path, errors="replace") as file:
            for line in file:
                match = self.LINE_PATTERN.match(line.rstrip("\n"))
                if not match:
                    continue
                timestamp, worker, kind, rest = match.groups()
                worker = worker or "local"       # lines from before there were two cards
                if kind.startswith("ENCODE"):
                    file_being_encoded_by_worker[worker] = rest
                    self.hdr_by_path[rest] = "hdr=1" in kind
                elif worker in file_being_encoded_by_worker:
                    source_path = file_being_encoded_by_worker.pop(worker)
                    self.finish_by_path[source_path] = (timestamp, CARD_NAMES.get(worker, worker))

    def finished(self, final_path):
        """Find the finish time and card; the log names the source, which may have had another extension."""
        if final_path in self.finish_by_path:
            return self.finish_by_path[final_path]
        base_path = os.path.splitext(final_path)[0]
        for source_path, finish in self.finish_by_path.items():
            if os.path.splitext(source_path)[0] == base_path:
                return finish
        return ("?", "?")

    def was_hdr(self, final_path):
        base_path = os.path.splitext(final_path)[0]
        for source_path, was_hdr in self.hdr_by_path.items():
            if os.path.splitext(source_path)[0] == base_path:
                return was_hdr
        return None


class EncodedFile:
    """One line of the report."""

    def __init__(self, final_path, original_size, new_size, finished_at, card, original, new):
        self.final_path = final_path
        self.title = os.path.splitext(os.path.basename(final_path))[0]
        self.original_size = int(original_size)
        self.new_size = int(new_size)
        self.finished_at = finished_at
        self.card = card
        self.original = original or MediaFileDetails("not recorded", "not recorded")
        self.new = new or MediaFileDetails("file no longer found", "file no longer found")

    def as_text(self):
        percent_saved = 100 * (1 - self.new_size / self.original_size) if self.original_size else 0
        return "\n".join([
            f"{self.finished_at}  [{self.card}]  {self.title}",
            f"    Size:    {gigabytes(self.original_size)} -> {gigabytes(self.new_size)}   (saved {percent_saved:.0f}%)",
            f"    Video:   {self.original.video_summary}",
            f"         -> {self.new.video_summary}",
            f"    Audio:   {self.original.audio_summary}",
            f"         -> {self.new.audio_summary}",
        ])


class EncodeReport:
    """Puts everything together and writes report.txt."""

    def __init__(self):
        self.originals = DetailsStore(f"{DATA_FOLDER}/originals.tsv")
        self.encoded_details = DetailsStore(f"{DATA_FOLDER}/encoded-details.tsv")
        self.library_scan = LibraryScan(f"{DATA_FOLDER}/library-encodings.tsv")
        self.encode_log = EncodeLog(f"{DATA_FOLDER}/encode.log")

    def collect_encoded_files(self):
        encoded_files = []
        for row in read_tab_separated_lines(f"{DATA_FOLDER}/done.tsv"):
            final_path, original_size, new_size = row[:3]
            finished_at, card = self.encode_log.finished(final_path)
            original = self.find_original_details(final_path)
            new = self.encoded_details.get(final_path)
            if new is None and os.path.isfile(final_path):
                new = self.encoded_details.save(final_path)
            encoded_files.append(EncodedFile(final_path, original_size, new_size, finished_at, card, original, new))
        return encoded_files

    def find_original_details(self, final_path):
        if self.originals.has(final_path):
            return self.originals.get(final_path)
        base_path = os.path.splitext(final_path)[0]         # original may have been .mp4/.m2ts
        for original_path in self.originals.details_by_path:
            if os.path.splitext(original_path)[0] == base_path:
                return self.originals.get(original_path)
        return self.library_scan.original_details(final_path, self.encode_log.was_hdr(final_path))

    def write(self):
        encoded_files = self.collect_encoded_files()
        total_before = sum(item.original_size for item in encoded_files)
        total_after = sum(item.new_size for item in encoded_files)
        files_per_card = {}
        for item in encoded_files:
            files_per_card[item.card] = files_per_card.get(item.card, 0) + 1
        header = [
            "MEDIA ENCODE REPORT",
            f"Updated:  {time.strftime('%F %H:%M')}",
            f"Files:    {len(encoded_files)}   ("
            + ", ".join(f"{card}: {count}" for card, count in sorted(files_per_card.items())) + ")",
            f"Size:     {gigabytes(total_before)} -> {gigabytes(total_after)}   "
            f"(saved {gigabytes(total_before - total_after)})",
            "=" * 78,
        ]
        body = [item.as_text() for item in sorted(encoded_files, key=lambda item: item.finished_at)]
        temporary_file = REPORT_FILE + ".tmp"
        with open(temporary_file, "w") as file:
            file.write("\n".join(header) + "\n\n" + "\n\n".join(body) + "\n")
        os.replace(temporary_file, REPORT_FILE)        # readers never see a half-written report


def save_all_waiting_originals():
    """Save details of every file still waiting in the backlog or queue."""
    originals = DetailsStore(f"{DATA_FOLDER}/originals.tsv")
    finished_or_skipped = {row[0] for name in ("done.tsv", "skipped.tsv")
                           for row in read_tab_separated_lines(f"{DATA_FOLDER}/{name}")}
    waiting_paths = [row[-1] for row in read_tab_separated_lines(f"{DATA_FOLDER}/candidates.tsv")]
    for queue_file in glob.glob(f"{QUEUE_FOLDER}/*"):          # inbox not yet moved into the database
        waiting_paths += [row[0] for row in read_tab_separated_lines(queue_file)]
    try:                                                         # the queue database
        import sqlite3
        with sqlite3.connect(f"file:{DATA_FOLDER}/macenc.db?mode=ro", uri=True, timeout=10) as con:
            waiting_paths += [row[0] for row in con.execute("SELECT path FROM queue")]
    except sqlite3.Error:
        pass
    still_to_save = [path for path in dict.fromkeys(waiting_paths)
                     if path not in finished_or_skipped and not originals.has(path) and os.path.isfile(path)]
    print(f"Saving details of {len(still_to_save)} originals...", flush=True)
    for count, path in enumerate(still_to_save, 1):
        originals.save(path)
        if count % 100 == 0:
            print(f"  {count}/{len(still_to_save)}", flush=True)
    print("Done.")


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else "build"
    if command == "describe":
        details = MediaFileDetails.read_from_file(sys.argv[2])
        print(f"Video: {details.video_summary}\nAudio: {details.audio_summary}")
    elif command == "remember":
        DetailsStore(f"{DATA_FOLDER}/originals.tsv").save(sys.argv[2])
    elif command == "snapshot":
        save_all_waiting_originals()
    elif command == "build":
        EncodeReport().write()
    else:
        print(__doc__)
