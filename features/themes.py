"""Themes (1.37.0): the look of the dashboard, chosen by the user.

Ten themes ship with it. Each theme is one block of CSS custom properties in web/features/themes.css
under <html data-theme="…">; adding a theme later means adding one CSS block and one line to
BUILTIN_THEMES below — no other changes. The choice is saved here (config.json, section "themes") so
every device gets the same look, and the dashboard also remembers it in the browser (macenc.theme) so
the login page can use it before logging in; the browser copy wins when both exist.

Users can also create and upload their own themes: a small JSON file with an id, a name, a list of
the values macenc knows about, and optional simple extra CSS. Uploads are kept in DATA/themes/
(part of the data folder, so move-data and backups include them), checked when they arrive (size
limit, safe characters, only known settings), listed by /api/themes and offered in the picker next
to the built-in ones. A custom theme's values are applied the same way as the built-in ones: as CSS
custom properties on <html>, plus its simple rules under <html data-theme="custom:<id>">.
"""
import json, re, time

from macenc_features import Feature

# The built-in themes, in the order the picker shows them. "system" follows the OS light/dark setting.
BUILTIN_THEMES = [
    ["apple-tv", "Apple TV (default)"],
    ["light", "Light"],
    ["macos", "macOS Sonoma"],
    ["windows", "Windows 11"],
    ["linux", "Linux (GNOME)"],
    ["android", "Android 14"],
    ["roku", "Roku"],
    ["webos", "webOS"],
    ["vaporwave", "Vaporwave"],
    ["matrix", "Matrix"],
    ["system", "Follow the system"],
]

DEFAULT_THEME = "apple-tv"          # the look macenc has always had; kept as the default

# What a custom theme may set: the custom properties macenc's CSS uses. Anything else is refused.
ALLOWED_KEYS = {
    "--bg", "--panel", "--panel2", "--line", "--solid", "--text", "--muted",
    "--accent", "--good", "--warn", "--bad", "--radius", "--glass", "--shadow", "color-scheme",
}
NAME_OK = re.compile(r"^[a-z0-9][a-z0-9-]{1,39}$")        # also the file name in DATA/themes/
MAX_BYTES = 20_000                  # a theme file is small text; refuse anything near this


def themes_folder():
    import macenc_core as core
    return core.DATA / "themes"


def custom_themes():
    """[(id, name)] of the uploaded themes in DATA/themes/, in name order. Broken files are skipped."""
    folder = themes_folder()
    found = []
    if folder.is_dir():
        for path in sorted(folder.glob("*.json")):
            try:
                theme = json.loads(path.read_text(encoding="utf-8"))
                found.append((str(theme["id"]), str(theme["name"])))
            except (OSError, ValueError, KeyError, TypeError):
                continue
    return sorted(found, key=lambda pair: pair[1].lower())


def picker_options():
    """The choices of the Theme setting: built-ins, then the user's own themes, then "system"."""
    return (BUILTIN_THEMES
            + [[f"custom:{theme_id}", f"{name} (my theme)"] for theme_id, name in custom_themes()]
            + [["system", "Follow the system"]])


def check_theme(theme):
    """One uploaded theme dict, checked. Raises ValueError in plain English. Returns it cleaned."""
    if not isinstance(theme, dict):
        raise ValueError("A theme must be a JSON object with id, name and values.")
    theme_id = str(theme.get("id") or "").strip().lower()
    if not NAME_OK.match(theme_id):
        raise ValueError("Theme id: 2–40 characters, lowercase letters, numbers and - only "
                         "(it becomes the file name in the data folder).")
    name = " ".join(str(theme.get("name") or "").split())[:60]
    if not name:
        raise ValueError("Give the theme a name.")
    values = theme.get("values")
    if not isinstance(values, dict) or not values:
        raise ValueError("A theme needs at least one value under \"values\".")
    clean = {}
    for key, value in values.items():
        key = str(key).strip()
        value = " ".join(str(value).split())
        if key not in ALLOWED_KEYS:
            raise ValueError("Unknown theme value \"" + key + "\". A theme may set: "
                             + ", ".join(sorted(ALLOWED_KEYS)) + ".")
        if not value or not re.match(r"^[^{}<>]*$", value):
            raise ValueError("The value of " + key + " looks wrong (no < > { } characters).")
        clean[key] = value
    extra = " ".join(str(theme.get("css") or "").split())[:4000]
    if extra and not re.match(r"^[A-Za-z0-9 .#\-\[\]()%,:'\"=+*/;]+$", extra):
        raise ValueError("The \"css\" part may only contain simple rules (no < > { } characters).")
    return {"id": theme_id, "name": name, "values": clean, "css": extra}


def save_theme(theme):
    """Write a checked theme to DATA/themes/<id>.json. Returns (id, name)."""
    theme = check_theme(theme)
    folder = themes_folder()
    folder.mkdir(parents=True, exist_ok=True)
    theme["saved"] = time.strftime("%Y-%m-%d %H:%M")
    (folder / f"{theme['id']}.json").write_text(json.dumps(theme, indent=2) + "\n", encoding="utf-8")
    return theme["id"], theme["name"]


def theme_file(theme_id):
    """The saved theme dict for an id like "custom:my-look", or None."""
    theme_id = str(theme_id or "")
    if not theme_id.startswith("custom:"):
        return None
    path = themes_folder() / f"{theme_id[len('custom:'):].strip().lower()}.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def delete_theme(theme_id):
    """Remove DATA/themes/<id>.json. Raises ValueError when there is no such theme."""
    path = themes_folder() / f"{str(theme_id).strip().lower()}.json"
    if not path.is_file():
        raise ValueError("No theme with the id \"" + str(theme_id) + "\".")
    path.unlink()


def api_themes(query):
    """GET /api/themes → the picker's options and the user's themes, for the dashboard."""
    return {"options": picker_options(), "custom": custom_themes()}


def api_theme_get(query):
    """GET /api/theme?id=custom:<id> → one saved theme (its values and css), or {} when unknown.
    The dashboard fetches this when a custom theme is chosen, on every page including the login page."""
    theme = theme_file((query or {}).get("id", [""])[0])
    if not theme:
        return {}
    return {"id": theme["id"], "name": theme["name"], "values": theme["values"], "css": theme.get("css", "")}


def api_theme_save(body):
    """POST /api/themes/save {id, name, values, css?} → saved. The picker comes back with it."""
    if not isinstance(body, dict):
        raise ValueError("Send the theme as JSON.")
    theme_id, name = save_theme(body)
    return {"message": "Theme \"" + name + "\" saved.", "id": theme_id, "name": name,
            "options": picker_options()}


def api_theme_delete(body):
    """POST /api/themes/delete {id} → deleted."""
    delete_theme((body or {}).get("id"))
    return {"message": "Theme deleted.", "options": picker_options(), "custom": custom_themes()}


def validate_themes(values, cfg):
    if values.get("theme") not in [t[0] for t in picker_options()]:
        raise ValueError("Themes: pick one of the listed themes.")


FEATURE = Feature(
    name="themes", title="Themes",
    description=("How the dashboard looks. Pick a theme and it applies on every page, on every device. "
                 "\"Follow the system\" uses your computer's light or dark setting. Your own uploaded "
                 "themes are listed here too — the card below shows how to make one."),
    settings="themes", defaults={"theme": DEFAULT_THEME},
    fields=[
        {"key": "theme", "label": "Theme", "type": "select", "options": BUILTIN_THEMES,   # real choices
         # filled in at start-up from picker_options() below, so uploaded themes appear too
         "help": "Each theme is a complete look: colours, buttons and shapes. \"Follow the system\" "
                 "picks light or dark from your operating system."},
    ],
    settings_page="general",
    validate=validate_themes,
    get={"/api/themes": api_themes, "/api/theme": api_theme_get},
    post={"/api/themes/save": api_theme_save, "/api/themes/delete": api_theme_delete},
)

# The picker also offers the user's own themes; fill the choices in now that they can be listed.
FEATURE.fields[0]["options"] = picker_options()