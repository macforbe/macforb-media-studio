"""Quality per title (1.29.0): give one movie or show its own quality, on its details page.

  quality   "Best quality" CQ and bitrate caps (no animation step), e.g. for favourites and grainy classics
  normal    the Settings → Encoding preset (same as not choosing)
  smaller   "Smaller files" CQ and caps
  never     never encoded: dropped from the waiting list and the queue

Optional (Settings → Encoding → Quality per title): blockbusters get Best quality by themselves, using the same
rule as Settings → Integrations → Popularity (IMDb votes, or new and popular; minimum rating). A choice made on
a title's page always wins over that.

Choices are kept in title-quality.json in the data folder, by Radarr movie / Sonarr series, with the title's
folder: the encoder matches a file by that folder, so it doesn't need Radarr/Sonarr while encoding.
A choice only changes files that aren't encoded yet. Originals aren't kept after an encode, so a file that was
already encoded can't be done again at better quality (that needs a fresh download from Radarr/Sonarr).
"""
import json, os, threading, time

from macenc_features import Feature

LEVELS = {"quality": "Best quality", "normal": "Normal (Settings)", "smaller": "Smaller files", "never": "Never encode"}
_cache = {"mtime": None, "titles": {}}
_lock = threading.Lock()


def store_file():
    import macenc_core as core
    return core.DATA / "title-quality.json"


def titles():
    """{"movie:81": {"level", "folder", "title", "set"}}, re-read when the file changes."""
    path = store_file()
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return {}
    if _cache["mtime"] != mtime:
        try:
            _cache.update(titles=json.loads(path.read_text()), mtime=mtime)
        except (OSError, ValueError):
            return {}
    return _cache["titles"]


def save(all_titles):
    path = store_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(all_titles, indent=1, sort_keys=True))
    temporary.replace(path)


def choice_for(path):
    """The choice that covers this file (its folder is the title's folder), or None."""
    for choice in titles().values():
        folder = choice.get("folder", "").rstrip("/")
        if folder and path.startswith(folder + "/"):
            return choice
    return None


def blockbuster_reason(app, item_id, cfg):
    """Why Radarr/Sonarr's movie/show counts as a blockbuster ("1,516,305 IMDb votes"), or None.
    Same rule as the Popularity setting (arr_popularity.py). None when Radarr/Sonarr can't be asked."""
    import arr_extras, arr_popularity
    try:
        url, key = arr_extras.connection(cfg, app)
        if not url:
            return None
        if app == "radarr":
            choice, why = arr_popularity.movie_choice(arr_popularity.request(url, key, f"movie/{item_id}"), cfg["popularity"])
        else:
            choice, why = arr_popularity.show_choice(arr_popularity.request(url, key, f"series/{item_id}"), cfg["popularity"])
    except Exception:
        return None
    return why if choice == "4K" else None


# ---- hooks the encoder calls (macenc_core.py) ----
def encode_quality(path, cfg):
    choice = choice_for(path)
    if choice:                                   # chosen on the title's page: always wins
        return choice["level"] if choice["level"] in ("quality", "smaller") else None
    if cfg["title_quality"].get("blockbusters"):
        import arr_extras
        app, item = arr_extras.find_item(path)
        if item and blockbuster_reason(app, item["id"], cfg):
            return "quality"
    return None


def exclude(path, cfg):
    choice = choice_for(path)
    return f"never encode ({choice.get('title', '')})" if choice and choice["level"] == "never" else None


# ---- web ----
def title_info(key):
    """(title, folder) for "movie:<id>" / "show:<id>" from Radarr/Sonarr."""
    import macenc_library as library
    kind, _, item_id = key.partition(":")
    if kind not in ("movie", "show") or not item_id.isdigit():
        raise ValueError("Unknown title.")
    items = library.movies() if kind == "movie" else library.shows()
    item = next((x for x in items if x["id"] == int(item_id)), None)
    if not item:
        raise ValueError("Radarr/Sonarr doesn't know this title any more.")
    folder = os.path.dirname(item["file"]) if kind == "movie" else item["folder"]
    if not folder:
        raise ValueError("This movie has no file yet, so there's nothing to set.")
    return f"{item['title']} ({item['year']})" if item.get("year") else item["title"], folder


def api_get(query):
    import macenc_core as core
    key = (query.get("key") or [""])[0]
    choice, cfg = titles().get(key), core.load_config()
    answer = {"level": choice["level"] if choice else "normal", "levels": LEVELS, "chosen": bool(choice), "auto": None}
    kind, _, item_id = key.partition(":")
    if not choice and cfg["title_quality"].get("blockbusters") and item_id.isdigit():
        why = blockbuster_reason("radarr" if kind == "movie" else "sonarr", int(item_id), cfg)
        if why:                                  # Best quality by itself: a blockbuster
            answer.update(level="quality", auto=f"Blockbuster ({why}), so Best quality by itself.")
    return answer


def api_set(data):
    key, level = data.get("key", ""), data.get("level", "")
    if level not in LEVELS:
        raise ValueError("Unknown quality choice.")
    title, folder = title_info(key)
    with _lock:
        all_titles = dict(titles())
        import macenc_core as core
        if level == "normal" and not core.load_config()["title_quality"].get("blockbusters"):
            all_titles.pop(key, None)            # nothing to remember: it's the same as not choosing
        elif level == "normal":                  # kept, so the blockbuster rule doesn't switch it back to Best quality
            all_titles[key] = {"level": "normal", "folder": folder, "title": title, "set": time.strftime("%Y-%m-%d %H:%M")}
        else:
            all_titles[key] = {"level": level, "folder": folder, "title": title, "set": time.strftime("%Y-%m-%d %H:%M")}
        save(all_titles)
    import macenc_core as core
    core.log_line(f"quality for {title}: {LEVELS[level]}")
    note = {"quality": "Its files that aren't encoded yet will use Best quality.",
            "smaller": "Its files that aren't encoded yet will use Smaller files.",
            "never": "It's off the waiting list and won't be encoded.",
            "normal": "It uses the quality from Settings → Encoding again."}[level]
    return {"message": f"{title}: {LEVELS[level]}. {note}", "level": level}


FEATURE = Feature(
    name="title_quality", title="Quality per title",
    description=("Give one movie or show its own quality on its details page (click its poster): Best quality for "
                 "favourites, Smaller files, or Never encode. Only files that aren't encoded yet change."),
    settings="title_quality", defaults={"blockbusters": False},
    fields=[{"key": "blockbusters", "type": "bool", "label": "Blockbusters get Best quality by themselves",
             "help": "Uses the rule from Settings → Integrations → Popularity (IMDb votes, or new and popular, and a minimum "
                     "rating). Their files come out bigger. A choice on a title's own page always wins."}],
    settings_page="encoding",
    get={"/api/title-quality": api_get}, post={"/api/title-quality": api_set},
    hooks={"encode_quality": encode_quality, "exclude": exclude},
)
