"""Search from anywhere (1.32.0): press Ctrl+K (⌘K on a Mac) or "/" on any page.

Type part of a title to jump to its page, or the name of a page, a Settings section or an action
("pause", "scan", "settings plex"). The titles come from Radarr and Sonarr (the same lists as the
Movies and TV Shows tabs, cached for a minute); the pages and actions live in web/features/search.js.
"""
import re

from macenc_features import Feature

MAX_RESULTS = 12


def words(text):
    return re.findall(r"[a-z0-9]+", text.lower())


def score(title, query_words):
    """0 = no match. Higher is better: the whole title starts with the query, then a word starts with it…"""
    title_words = words(title)
    joined = " ".join(title_words)
    if not query_words or not all(any(word.startswith(part) for word in title_words) or part in joined for part in query_words):
        return 0
    query = " ".join(query_words)
    return (3 if joined.startswith(query) else 2 if f" {query}" in f" {joined}" else 1) * 100 - len(joined) / 100


def api_search(query):
    """GET /api/search?q=… → {"items": [{kind, id, title, year, poster, details, sub}]}"""
    import macenc_library as library
    text = (query.get("q") or [""])[0][:100]
    query_words = words(text)
    if not query_words:
        return {"items": []}
    found = []
    for kind, loader in (("movie", library.movies), ("show", library.shows)):
        try:
            items = loader()
        except Exception:                          # Radarr/Sonarr not set up or offline: search the other one
            continue
        for item in items:
            points = score(f"{item.get('title', '')} {item.get('year', '')}", query_words)
            if points:
                poster = (f"id={item['id']}" if kind == "movie" else f"tv=1&id={item['id']}") if item.get("has_poster") else ""
                found.append((points, {"kind": kind, "id": item["id"], "title": item.get("title", ""), "year": item.get("year") or "",
                                       "poster": poster, "details": f"{kind}={item['id']}",
                                       "sub": "Movie" if kind == "movie" else "TV show"}))
    found.sort(key=lambda pair: -pair[0])
    return {"items": [item for points, item in found[:MAX_RESULTS]]}


FEATURE = Feature(
    name="search", title="Search",
    description="Ctrl+K or / on any page: find a movie or show, a page, a Settings section or an action.",
    get={"/api/search": api_search},
)
