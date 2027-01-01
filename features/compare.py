"""Before/after pictures (1.32.0): see what an encode did to the picture.

Just before the original is replaced (hook "before_replace", called by encode.sh), macenc saves the same
moments of the original and of the encode as pictures: at 20 %, 50 % and 80 % of the film. They're made
with the processor (not the GPU), at low priority, and take a few seconds. HDR is tone-mapped to normal
colours so it looks right in a browser (if this ffmpeg has the zscale and tonemap filters).

On the movie's or episode's page, "Before / after" shows them with a slider. Kept in DATA/frames/<id>/;
only the newest "keep" sets are kept (about 1 MB each).
"""
import hashlib, json, os, re, shutil, subprocess, time

from macenc_features import Feature, Raw

MOMENTS = (0.2, 0.5, 0.8)
WIDTH = 1600
HDR_FILTER = ("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=tonemap=hable:desat=0,"
              "zscale=t=bt709:m=bt709:r=tv,format=yuv420p,")
_filters = {}


def frames_folder():
    import macenc_core as core
    return core.DATA / "frames"


def key_for(path):
    return hashlib.md5(path.encode()).hexdigest()[:16]


def can_tonemap():
    """Does this ffmpeg have zscale + tonemap? (asked once per process)"""
    if "tonemap" not in _filters:
        try:
            output = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True, timeout=20).stdout
            _filters["tonemap"] = " zscale " in output and " tonemap " in output
        except (OSError, subprocess.SubprocessError):
            _filters["tonemap"] = False
    return _filters["tonemap"]


def probe(path, entries):
    try:
        return subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", entries,
                               "-of", "default=nw=1:nk=1", path], capture_output=True, text=True, timeout=30).stdout.split()
    except (OSError, subprocess.SubprocessError):
        return []


def grab(path, seconds, hdr, out_file):
    """One picture of `path` at `seconds`, as a JPEG. CPU decoding, low priority."""
    picture_filter = (HDR_FILTER if hdr and can_tonemap() else "") + f"scale='min({WIDTH},iw)':-2"
    command = ["nice", "-n", "15", "ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-ss", f"{seconds:.2f}",
               "-i", path, "-frames:v", "1", "-vf", picture_filter, "-q:v", "3", "-y", str(out_file)]
    subprocess.run(command, capture_output=True, timeout=120)
    return out_file.exists() and out_file.stat().st_size > 0


def before_replace(encoded, source, final, cfg):
    settings = cfg["compare"]
    import macenc_core as core
    if not settings.get("enabled", True) and source not in core.trial_files():   # a trial is judged by its pictures
        return []
    try:
        length = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                                       "default=nw=1:nk=1", encoded], capture_output=True, text=True, timeout=30).stdout.strip())
    except (ValueError, OSError, subprocess.SubprocessError):
        return ["before/after pictures: couldn't read the length"]
    transfer = (probe(source, "stream=color_transfer") or [""])[0]
    hdr = transfer in ("smpte2084", "arib-std-b67")
    folder = frames_folder() / key_for(final)
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True, exist_ok=True)
    moments = []
    for number, share in enumerate(MOMENTS, 1):
        seconds = length * share
        if grab(source, seconds, hdr, folder / f"a{number}.jpg") and grab(encoded, seconds, hdr, folder / f"b{number}.jpg"):
            moments.append({"n": number, "seconds": round(seconds)})
    if not moments:
        shutil.rmtree(folder, ignore_errors=True)
        return ["before/after pictures: ffmpeg couldn't make them"]
    (folder / "meta.json").write_text(json.dumps({
        "final": final, "name": os.path.basename(final), "moments": moments, "hdr": hdr,
        "tonemapped": hdr and can_tonemap(), "at": time.time(),
        "sizes": [os.path.getsize(source), os.path.getsize(encoded)]}))
    prune(int(settings.get("keep", 400)))
    return []


def prune(keep):
    """Only the newest `keep` sets stay."""
    folders = [folder for folder in frames_folder().glob("*") if folder.is_dir()]
    folders.sort(key=lambda folder: folder.stat().st_mtime, reverse=True)
    for folder in folders[keep:]:
        shutil.rmtree(folder, ignore_errors=True)


def api_compare(query):
    """GET /api/compare?path=FILE → {"found", "moments": [{n, seconds}], "hdr", "sizes"}"""
    path = (query.get("path") or [""])[0]
    meta_file = frames_folder() / key_for(path) / "meta.json"
    if not path or not meta_file.exists():
        return {"found": False}
    meta = json.loads(meta_file.read_text())
    return dict(meta, found=True, key=key_for(path))


def api_picture(query):
    """GET /api/compare/picture?key=…&n=1&which=a|b → the JPEG (a = original, b = encode)."""
    key, number, which = (query.get("key") or [""])[0], (query.get("n") or [""])[0], (query.get("which") or [""])[0]
    if not re.fullmatch(r"[0-9a-f]{16}", key) or not re.fullmatch(r"[1-9]", number) or which not in ("a", "b"):
        raise ValueError("Bad picture address.")
    picture = frames_folder() / key / f"{which}{number}.jpg"
    if not picture.is_file():
        raise ValueError("No such picture.")
    return Raw(picture.read_bytes(), "image/jpeg", [("Cache-Control", "private, max-age=86400")])


FEATURE = Feature(
    name="compare", title="Before/after pictures",
    description=("Just before an original is replaced, macenc saves three moments of the film from the original and "
                 "from the encode. Compare them with a slider on the movie's or episode's page. Made with the "
                 "processor at low priority, a few seconds per file, about 1 MB each."),
    settings="compare", defaults={"enabled": True, "keep": 400},
    fields=[
        {"key": "enabled", "type": "bool", "switch": True, "label": "Before/after pictures",
         "on": "On: 3 pictures of each file are saved before the original is replaced (a few seconds on the CPU).",
         "off": "Off: no pictures are saved."},
        {"key": "keep", "type": "int", "label": "Keep the pictures of the last … encodes", "min": 10, "max": 5000},
    ],
    settings_page="encoding",
    get={"/api/compare": api_compare, "/api/compare/picture": api_picture},
    hooks={"before_replace": before_replace},
)
