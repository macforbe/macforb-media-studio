"""Movie night (1.70.0): say how long you have, who's watching and your mood, and get three movies you already own.

Uses the movie details macenc already gets from Radarr (macenc_library.movies). The better a movie's scores, the
more often it's drawn, but every movie has a chance. "We're watching this" and "Seen it" are remembered in
macenc.db, so those movies stay out of the draw for a while. Nothing is sent anywhere and no file is touched.
"""
import os, random, time

from macenc_features import Feature

SHORTEST = 40                        # minutes: shorter ones are extras and short films, not a movie night
REST_DAYS = {"watch": 365, "seen": 3650}   # how long a movie stays out of the draw
TIMES = (0, 90, 120, 150)            # minutes you have; 0: no limit
KIDS = {"G", "PG", "U", "TV-Y", "TV-Y7", "TV-G", "TV-PG"}
TEENS = KIDS | {"PG-13", "12", "12A", "TV-14"}
WHO = {"all": None, "teens": TEENS, "kids": KIDS}      # None: every movie. Otherwise a movie without a rating is left out
MOODS = {
    "any": (),
    "laugh": ("Comedy",),
    "thrill": ("Action", "Adventure", "Thriller", "Crime"),
    "scare": ("Horror",),
    "escape": ("Science Fiction", "Fantasy"),
    "cozy": ("Family", "Animation", "Romance", "Music"),
    "story": ("Drama", "Mystery", "History", "War", "Documentary"),
}


def db():
    import macenc_core as core
    con = core.db()
    con.execute("CREATE TABLE IF NOT EXISTS movie_night (movie TEXT PRIMARY KEY, what TEXT, at REAL)")
    return con


def key_of(movie):
    """The same for two copies of one movie."""
    return str(movie.get("tmdb") or f"{movie['title']} ({movie['year']})")


def score(movie):
    """0-10, the average of the scores it has (Rotten Tomatoes and Metacritic count to 100); None without any."""
    found = [value / 10 if name in ("rottenTomatoes", "metacritic") else value for name, value in movie["ratings"].items()]
    return sum(found) / len(found) if found else None


def resting():
    """Movies to leave out: watched or already seen."""
    with db() as con:
        return {movie for movie, what, at in con.execute("SELECT movie, what, at FROM movie_night")
                if time.time() - at < REST_DAYS.get(what, 0) * 86400}


def fits(movie, minutes, who, mood):
    allowed, genres = WHO[who], MOODS[mood]
    if not movie["file"] or 0 < movie["runtime"] < SHORTEST or (minutes and not 0 < movie["runtime"] <= minutes):
        return False
    if allowed is not None and movie["cert"] not in allowed:
        return False
    if who == "kids" and "Horror" in movie["genres"]:
        return False
    return not genres or any(genre in movie["genres"] for genre in genres)


def draw(movies, count, shown=(), dice=random):
    """Up to count different movies by chance, better ones more often; ones just shown only when nothing else is left."""
    left = {key_of(movie): movie for movie in movies}
    picked, collections = [], set()
    while left and len(picked) < count:
        fresh = [key for key, movie in left.items() if movie["id"] not in shown and movie["collection"] not in collections]
        keys = fresh or [key for key, movie in left.items() if movie["id"] not in shown] or list(left)
        weights = [max(1.0, (score(left[key]) or 5.5) - 3.5) ** 2 for key in keys]
        movie = left.pop(dice.choices(keys, weights)[0])
        if not os.path.exists(movie["file"]):           # its drive isn't there, or it was just replaced
            continue
        picked.append(movie)
        if movie["collection"]:
            collections.add(movie["collection"])
    return picked


def public(movie):
    found = score(movie)
    return {"id": movie["id"], "title": movie["title"], "year": movie["year"], "runtime": movie["runtime"], "cert": movie["cert"],
            "genres": movie["genres"], "overview": movie["overview"], "score": round(found, 1) if found else None,
            "trailer": movie["trailer"], "has_poster": movie["has_poster"], "res": movie["res"]}


def api_pick(body):
    """POST /api/movie-night/pick {minutes, who, mood, count, shown: [ids]} → {"items": [...], "fits": how many could be drawn}."""
    import macenc_library
    minutes, who, mood = body.get("minutes") or 0, body.get("who") or "all", body.get("mood") or "any"
    if minutes not in TIMES or who not in WHO or mood not in MOODS:
        raise ValueError("Unknown choice.")
    rest = resting()
    pool = [movie for movie in macenc_library.movies() if fits(movie, minutes, who, mood) and key_of(movie) not in rest]
    shown = {number for number in body.get("shown") or [] if isinstance(number, int)}
    items = draw(pool, 1 if body.get("count") == 1 else 3, shown)
    return {"items": [public(movie) for movie in items], "fits": len({key_of(movie) for movie in pool}), "resting": len(rest)}


def api_mark(body):
    """POST /api/movie-night/mark {id, what: watch | seen | undo} → remember it, or take that back."""
    import macenc_library
    movie = next((movie for movie in macenc_library.movies() if movie["id"] == body.get("id")), None)
    if not movie or body.get("what") not in (*REST_DAYS, "undo"):
        raise ValueError("That movie isn't in your library any more.")
    with db() as con:
        con.execute("DELETE FROM movie_night WHERE movie=?", (key_of(movie),))
        if body["what"] != "undo":
            con.execute("INSERT INTO movie_night VALUES(?,?,?)", (key_of(movie), body["what"], time.time()))
    return {"message": {"watch": "Enjoy the movie!", "seen": f"{movie['title']} won't come up again.",
                        "undo": f"{movie['title']} can come up again."}[body["what"]]}


def api_reset(body):
    """POST /api/movie-night/reset → every movie can be drawn again."""
    with db() as con:
        con.execute("DELETE FROM movie_night")
    return {"message": "Every movie can come up again."}


FEATURE = Feature(
    name="movie_night", title="Movie night",
    description="Can't decide? Say how long you have and your mood, and macenc picks from the movies you own.",
    post={"/api/movie-night/pick": api_pick, "/api/movie-night/mark": api_mark, "/api/movie-night/reset": api_reset},
    tab={"label": "Movie night", "after": "mov"},
)
