#!/usr/bin/env python3
"""Pick 4K or 1080p for each new movie or show by how popular it is (Settings → Popularity).

Radarr and Sonarr already carry IMDb votes and ratings, TMDb popularity and (Radarr only) Rotten
Tomatoes scores, so no extra website or API key is needed.

A movie gets the 4K profile when it is a blockbuster:
  - it has at least `min_votes` IMDb votes (default 250,000), or
  - it is new (out in cinemas less than `new_days` days ago, or not out yet) and its TMDb popularity
    is at least `new_min_popularity` (new films haven't collected many votes yet),
  and its ratings, when it has them, are at least `min_rating` (IMDb) and `min_rotten_tomatoes`.
Every other movie gets the 1080p profile.

Only movies that are monitored, have no file yet, aren't downloading and haven't been decided are
touched. The decision is saved as a Radarr tag ("macenc-4k" or "macenc-1080p"), so a profile you
change by hand afterwards is never changed back. After deciding, macenc asks Radarr to search.

Shows (Sonarr) work the same way, by votes and rating only (Sonarr has no popularity number), and
only for shows with no episodes downloaded yet.

Runs every 5 minutes from the dashboard service. Usage: arr_popularity.py [--dry-run]
  --dry-run  show what would be decided, even when the setting is off; changes nothing
"""
import datetime, json, os, sys, urllib.request
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import macenc_core as core  # noqa: E402
import arr_notify  # noqa: E402

TAG_4K, TAG_1080P = "macenc-4k", "macenc-1080p"


def request(app_url, key, path, method="GET", body=None):
    """One Radarr/Sonarr API call; returns the decoded JSON answer."""
    call = urllib.request.Request(f"{app_url.rstrip('/')}/api/v3/{path}", method=method,
                                  data=json.dumps(body).encode() if body is not None else None,
                                  headers={"X-Api-Key": key, "Content-Type": "application/json"})
    with urllib.request.urlopen(call, timeout=30) as response:
        return json.loads(response.read() or b"null")


def profile_ids(app_url, key, wanted_names):
    """{profile name: id} for the names asked for; raises a plain message if one is missing."""
    by_name = {profile["name"]: profile["id"] for profile in request(app_url, key, "qualityprofile")}
    missing = [name for name in wanted_names if name not in by_name]
    if missing:
        raise ValueError(f"quality profile not found: {', '.join(missing)} (have: {', '.join(by_name)})")
    return {name: by_name[name] for name in wanted_names}


def tag_ids(app_url, key, dry_run):
    """{label: id} for our two tags, creating them the first time."""
    labels = {tag["label"]: tag["id"] for tag in request(app_url, key, "tag")}
    for label in (TAG_4K, TAG_1080P):
        if label not in labels:
            labels[label] = -1 if dry_run else request(app_url, key, "tag", "POST", {"label": label})["id"]
    return {label: labels[label] for label in (TAG_4K, TAG_1080P)}


def days_since(date_text):
    if not date_text:
        return None
    date = datetime.datetime.fromisoformat(date_text.replace("Z", "+00:00"))
    return (datetime.datetime.now(datetime.timezone.utc) - date).days


def movie_choice(movie, rules):
    """("4K" or "1080p", why) for one Radarr movie."""
    ratings = movie.get("ratings") or {}
    imdb_votes = (ratings.get("imdb") or {}).get("votes", 0) or 0
    imdb_rating = (ratings.get("imdb") or {}).get("value", 0) or 0
    rotten_tomatoes = (ratings.get("rottenTomatoes") or {}).get("value", 0) or 0
    popularity = movie.get("popularity", 0) or 0
    days_out = days_since(movie.get("inCinemas") or movie.get("digitalRelease") or movie.get("physicalRelease"))
    is_new = days_out is None or days_out < rules["new_days"]

    if imdb_votes and imdb_rating < rules["min_rating"]:
        return "1080p", f"IMDb rating {imdb_rating} is below {rules['min_rating']}"
    if rotten_tomatoes and rotten_tomatoes < rules["min_rotten_tomatoes"]:
        return "1080p", f"Rotten Tomatoes {rotten_tomatoes}% is below {rules['min_rotten_tomatoes']}%"
    if imdb_votes >= rules["min_votes"]:
        return "4K", f"{imdb_votes:,} IMDb votes"
    if is_new and popularity >= rules["new_min_popularity"]:
        return "4K", f"new film with TMDb popularity {popularity:.0f}"
    if is_new:
        return "1080p", f"new film, TMDb popularity {popularity:.0f} is below {rules['new_min_popularity']:g}"
    return "1080p", f"{imdb_votes:,} IMDb votes is below {rules['min_votes']:,}"


def show_choice(series, rules):
    """("4K" or "1080p", why) for one Sonarr show."""
    ratings = series.get("ratings") or {}
    votes, rating = ratings.get("votes", 0) or 0, ratings.get("value", 0) or 0
    if votes and rating < rules["min_rating"]:
        return "1080p", f"rating {rating} is below {rules['min_rating']}"
    if votes >= rules["sonarr_min_votes"]:
        return "4K", f"{votes:,} votes"
    return "1080p", f"{votes:,} votes is below {rules['sonarr_min_votes']:,}"


def decide_radarr(cfg, rules, dry_run):
    key, url = arr_notify.api_key(cfg, "radarr"), cfg["arr"]["radarr"]["url"]
    if not key or not url:
        return []
    profiles = profile_ids(url, key, [rules["radarr_4k_profile"], rules["radarr_1080p_profile"]])
    tags = tag_ids(url, key, dry_run)
    downloading = {item.get("movieId") for item in request(url, key, "queue?pageSize=1000").get("records", [])}

    chosen = {"4K": [], "1080p": []}
    messages = []
    for movie in request(url, key, "movie"):
        if (not movie.get("monitored") or movie.get("hasFile") or movie["id"] in downloading
                or set(movie.get("tags") or []) & set(tags.values())):
            continue
        choice, why = movie_choice(movie, rules)
        chosen[choice].append(movie["id"])
        messages.append(f"Popularity: {movie.get('title')} ({movie.get('year')}) → {choice} ({why})")
    if dry_run:
        return messages
    for choice, movie_ids in chosen.items():
        if not movie_ids:
            continue
        profile = rules["radarr_4k_profile"] if choice == "4K" else rules["radarr_1080p_profile"]
        request(url, key, "movie/editor", "PUT", {"movieIds": movie_ids, "qualityProfileId": profiles[profile],
                                                  "tags": [tags[TAG_4K if choice == "4K" else TAG_1080P]], "applyTags": "add"})
    all_ids = chosen["4K"] + chosen["1080p"]
    if all_ids:   # import lists are set not to search on add, so search now with the right profile
        request(url, key, "command", "POST", {"name": "MoviesSearch", "movieIds": all_ids})
    return messages


def decide_sonarr(cfg, rules, dry_run):
    key, url = arr_notify.api_key(cfg, "sonarr"), cfg["arr"]["sonarr"]["url"]
    if not rules["sonarr"] and not dry_run or not key or not url:
        return []
    profiles = profile_ids(url, key, [rules["sonarr_4k_profile"], rules["sonarr_1080p_profile"]])
    tags = tag_ids(url, key, dry_run)
    downloading = {item.get("seriesId") for item in request(url, key, "queue?pageSize=1000").get("records", [])}

    chosen = {"4K": [], "1080p": []}
    messages = []
    for series in request(url, key, "series"):
        episode_files = (series.get("statistics") or {}).get("episodeFileCount", 0)
        if (not series.get("monitored") or episode_files or series["id"] in downloading
                or set(series.get("tags") or []) & set(tags.values())):
            continue
        choice, why = show_choice(series, rules)
        chosen[choice].append(series["id"])
        messages.append(f"Popularity: {series.get('title')} (TV) → {choice} ({why})")
    if dry_run:
        return messages
    for choice, series_ids in chosen.items():
        if not series_ids:
            continue
        profile = rules["sonarr_4k_profile"] if choice == "4K" else rules["sonarr_1080p_profile"]
        request(url, key, "series/editor", "PUT", {"seriesIds": series_ids, "qualityProfileId": profiles[profile],
                                                   "tags": [tags[TAG_4K if choice == "4K" else TAG_1080P]], "applyTags": "add"})
    for series_id in chosen["4K"] + chosen["1080p"]:
        request(url, key, "command", "POST", {"name": "SeriesSearch", "seriesId": series_id})
    return messages


def pick_profiles(dry_run=False):
    """Decide every new movie/show. Returns plain-English messages (also written to the encode log)."""
    cfg = core.load_config()
    rules = cfg["popularity"]
    if not rules["enabled"] and not dry_run:
        return []
    messages, problems = [], []
    for app, decide in (("Radarr", decide_radarr), ("Sonarr", decide_sonarr)):
        try:
            messages += decide(cfg, rules, dry_run)
        except Exception as e:
            problems.append(f"Popularity: {app} check failed ({e})")
    if dry_run:
        return messages + problems
    for message in messages:
        core.log_line(message)
    # this runs every 5 minutes: write a problem to the log only when it changes, not every time
    with core.db() as con:
        problem_text = "; ".join(problems)
        if problem_text != core.meta_get(con, "popularity_last_problem", ""):
            core.meta_set(con, "popularity_last_problem", problem_text)
            core.log_line(problem_text or "Popularity: Radarr/Sonarr reachable again")
    return messages + problems


if __name__ == "__main__":
    results = pick_profiles(dry_run="--dry-run" in sys.argv)
    print("\n".join(results) if results else "Nothing to decide.")
