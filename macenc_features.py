#!/usr/bin/env python3
"""Feature hooks (1.25.0): add a feature by adding one file, without touching the rest of macenc.

Every file in features/ (not starting with "_") is a feature. It makes a Feature(...) called FEATURE,
which says what it adds; macenc connects each part by itself:

  settings + defaults + fields   its own section in config.json, and a card on the Settings page drawn
                                 from `fields` (saved and checked by type: no Settings code to write)
  get / post                     web routes, {"/api/<name>/...": function}; logged-in users only
  public_get                     web routes anyone can reach (the dashboard is public through a tunnel!):
                                 function(query, logged_in, headers); give away nothing private there
  tab                            a dashboard tab; its page is web/features/<name>.html (+ .js, .css)
  jobs                           background jobs run by the dashboard every N seconds
  hooks                          places in macenc that call every feature (see HOOKS below)
  toggle                         the on/off switch on the Requirements page

How to write one: features/README.md (with a copy-and-paste template). Feature files load in every
macenc process (encoders too), so keep their top level light: import big modules inside functions.
"""
import importlib.util, os, re, sys, threading, time, traceback

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import macenc_core as core  # noqa: E402

FEATURES_DIR = core.APP / "features"
WEB_DIR = core.APP / "web" / "features"

# The places in macenc that ask every feature (feature.hooks = {"name": function}):
HOOKS = {
    "after_encode": "after_encode(path, cfg) → list of log lines. A file was just replaced by its encode.",
    "requirements": "requirements(cfg) → list of items (macenc_requirements._item) for the Requirements page.",
    "heat": "heat(event, worker_id, temperature, cfg): event 'paused' (GPU reached pause_at) or 'resumed'. Called by the heat guard.",
    "encode_quality": "encode_quality(path, cfg) → 'quality', 'smaller' or None: a quality preset for this one file (macenc_core.quality).",
    "exclude": "exclude(path, cfg) → reason text or None: never encode this file (dropped from the backlog and the queue).",
    "keep_original": "keep_original(source, final, new_size, cfg) → where the original was moved, or None to delete it (features/keep_originals.py). The first feature that keeps it wins.",
    "before_replace": "before_replace(encoded, source, final, cfg) → list of log lines. The encode passed every check; the original is still in place.",
    "hold_worker": "hold_worker(worker_id, cfg) → reason text or None: pause this GPU now (heat guard; features/gpu_schedule.py).",
    "file_poster": "file_poster(path, cfg) → a query for /api/poster (like 'local=KEY'), or None: a poster for a file Radarr/Sonarr have none for (features/local_posters.py).",
    "new_install": "new_install(cfg): change cfg in place for a brand-new install (its first account was just made). Updates of an existing install never call it.",
    "plex_analyze_wait": "plex_analyze_wait(cfg) → reason text or None: hold macenc's Plex analyse requests for now (features/plex_schedule.py).",
}
FIELD_TYPES = ("bool", "text", "url", "secret", "int", "select", "folder", "folders")
NAME = re.compile(r"^[a-z][a-z0-9_]{1,30}$")


class Feature:
    def __init__(self, name, title, description="", settings=None, defaults=None, fields=(), settings_page="integrations",
                 validate=None, get=None, post=None, public_get=None, tab=None, jobs=(), hooks=None, toggle=None,
                 custom_card=False):
        """name: short id (also the file name). settings: its section in config.json (often the same as name).
        fields: [{"key", "label", "type": one of FIELD_TYPES, "help", "min", "max", "options", "placeholder"}].
        A "bool" field with "switch": True is drawn as a big On/Off switch at the top of the card that saves at once;
        its "on" / "off" texts say what each state means (use it for the feature's main "enabled" setting).
        validate(section, cfg): extra checks after the fields are saved; raise ValueError("plain English") to refuse.
        tab: {"label": "New", "after": "dash"} (after: the id of the tab it goes behind).
             {"hidden": True}: a page with no tab button, opened by the feature's own JS (showTab("<name>")).
        jobs: [{"name": "...", "every": seconds, "run": function}]. toggle(turn_on) → message.
        custom_card: the settings card is drawn by the page's own code (like API access's token list, 1.48.0),
        so it gets a card even with no fields."""
        if not NAME.match(name):
            raise ValueError(f"feature name {name!r}: lowercase letters, numbers and _ only")
        for field in fields:
            if field.get("type") not in FIELD_TYPES:
                raise ValueError(f"feature {name}: field {field.get('key')} has an unknown type {field.get('type')!r}")
        unknown_hooks = set(hooks or {}) - set(HOOKS)
        if unknown_hooks:
            raise ValueError(f"feature {name}: unknown hook(s) {', '.join(sorted(unknown_hooks))}")
        self.name, self.title, self.description = name, title, description
        self.settings, self.defaults, self.fields = settings, defaults or {}, list(fields)
        self.settings_page, self.validate = settings_page, validate
        self.get, self.post, self.tab = get or {}, post or {}, tab
        self.public_get = public_get or {}
        self.jobs, self.hooks, self.toggle = list(jobs), hooks or {}, toggle
        self.custom_card = custom_card

    def public(self):
        """What the web page needs to know (no functions, no secrets)."""
        files = {kind: (WEB_DIR / f"{self.name}.{kind}").is_file() for kind in ("html", "js", "css")}
        return {"name": self.name, "title": self.title, "description": self.description, "section": self.settings,
                "settings_page": self.settings_page, "fields": self.fields, "tab": self.tab, "files": files,
                "custom_card": self.custom_card}


_loaded = {"features": None, "errors": []}
_load_lock = threading.Lock()


def all_features():
    """{name: Feature}, loaded once per process, in file-name order. A feature that fails to load is left out
    and its error kept (shown on the About page), so one broken file can't stop macenc."""
    with _load_lock:
        if _loaded["features"] is None:
            features, errors = {}, []
            for path in sorted(FEATURES_DIR.glob("*.py")) if FEATURES_DIR.is_dir() else []:
                if path.name.startswith("_"):
                    continue
                try:
                    spec = importlib.util.spec_from_file_location(f"macenc_feature_{path.stem}", path)
                    module = importlib.util.module_from_spec(spec)
                    sys.modules[spec.name] = module        # like a normal import, so the module can be found again
                    try:
                        spec.loader.exec_module(module)
                    except BaseException:
                        sys.modules.pop(spec.name, None)
                        raise
                    feature = module.FEATURE
                    if feature.name != path.stem:
                        raise ValueError(f"FEATURE.name is {feature.name!r} but the file is {path.name}")
                    features[feature.name] = feature
                except Exception as error:
                    errors.append(f"{path.name}: {type(error).__name__}: {error}")
            _loaded.update(features=features, errors=errors)
        return _loaded["features"]


def load_errors():
    all_features()
    return list(_loaded["errors"])


def defaults():
    """Default settings of every feature, {section: {...}}, merged into core.DEFAULTS by load_config()."""
    return {feature.settings: feature.defaults for feature in all_features().values() if feature.settings}


def secret_fields():
    """[(section, key)] of every "secret" field: never sent back to the browser."""
    return [(feature.settings, field["key"]) for feature in all_features().values() if feature.settings
            for field in feature.fields if field["type"] == "secret"]


# ------------------------------------------------------------- settings ---
def clean_value(feature, field, value, old_value):
    """One posted value, checked and turned into the right type. Raises ValueError in plain English."""
    label, kind = field.get("label") or field["key"], field["type"]
    if kind == "bool":
        return bool(value)
    if kind == "int":
        try:
            number = int(str(value).strip())
        except (TypeError, ValueError):
            raise ValueError(f"{feature.title}: {label} must be a whole number.")
        low, high = field.get("min"), field.get("max")
        if (low is not None and number < low) or (high is not None and number > high):
            raise ValueError(f"{feature.title}: {label} must be between {low} and {high}.")
        return number
    text = str(value if value is not None else "").strip()
    if kind == "secret":
        return text or old_value                  # empty box = keep the saved one
    if kind == "url":
        text = text.rstrip("/")
        if text and not re.match(r"^https?://[^\s]+$", text):
            raise ValueError(f"{feature.title}: {label} must start with http:// or https://")
        return text or field.get("default", "")
    if kind == "select":
        def choices(f):
            for field_of_feature in f.fields:
                if field_of_feature["key"] == field["key"]:
                    return [option[0] if isinstance(option, (list, tuple)) else option
                            for option in field_of_feature.get("options", [])]
            return []
        options = choices(feature)
        if text not in options:
            # a feature may list its choices only when its file loads; ask the live feature now
            # (a theme picker offers the user's own uploaded themes, which can appear after start-up)
            live = all_features().get(feature.name)
            if live:
                options = choices(live)
        if text not in options:
            raise ValueError(f"{feature.title}: pick one of the choices for {label}.")
        return text
    if kind == "folder":
        text = text.rstrip("/")
        if text and (not text.startswith("/") or not os.path.isdir(text)):
            raise ValueError(f"{feature.title}: folder not found: {text}")
        return text
    if kind == "folders":                   # a list of folders (features/music.py): one per line
        lines = [str(line).strip().rstrip("/") for line in str(value or "").splitlines()]
        clean = []
        for line in lines:
            if not line:
                continue
            if not line.startswith("/") or not os.path.isdir(line):
                raise ValueError(f"{feature.title}: folder not found: {line}")
            if line not in clean:
                clean.append(line)
        return clean
    return text[:500]


def save_settings(cfg, posted):
    """Settings → Save for feature sections: cfg is changed in place (the caller saves it)."""
    for feature in all_features().values():
        section = feature.settings
        if not section or section not in posted or not isinstance(posted[section], dict):
            continue
        values = dict(cfg.get(section) or {})
        for field in feature.fields:
            if field["key"] in posted[section]:
                values[field["key"]] = clean_value(feature, field, posted[section][field["key"]], values.get(field["key"]))
        if feature.validate:
            feature.validate(values, cfg)
        cfg[section] = values


# ---------------------------------------------------------------- hooks ---
def run_hook(hook_name, *args):
    """Call one hook on every feature that has it. Returns [(feature name, result)]. A feature that fails
    gives ("name", "<error text>") instead of stopping the others."""
    if hook_name not in HOOKS:
        raise ValueError(f"unknown hook {hook_name}")
    results = []
    for feature in all_features().values():
        function = feature.hooks.get(hook_name)
        if function:
            try:
                results.append((feature.name, function(*args)))
            except Exception as error:
                results.append((feature.name, f"{feature.name}: {type(error).__name__}: {error}"))
    return results


class Raw:
    """A web answer that isn't JSON (a picture, a CSV file): return Raw(bytes, "image/jpeg") from a route."""
    def __init__(self, body, content_type, headers=()):
        self.body, self.content_type, self.headers = body, content_type, list(headers)


def route(method, path):
    """The feature function for a web request, or None. method: GET, POST or PUBLIC (a GET anyone may make)."""
    for feature in all_features().values():
        table = {"GET": feature.get, "POST": feature.post, "PUBLIC": feature.public_get}[method]
        if path in table:
            return table[path]
    return None


def toggle(name, turn_on):
    feature = all_features().get(name)
    if not feature or not feature.toggle:
        raise ValueError("Unknown switch.")
    return feature.toggle(turn_on)


def web_file(file_name):
    """(bytes, content type) of web/features/<name>.<html|js|css> for a loaded feature, else None."""
    match = re.match(r"^([a-z][a-z0-9_]*)\.(html|js|css)$", file_name)
    if not match or match.group(1) not in all_features():
        return None
    path = WEB_DIR / file_name
    if not path.is_file():
        return None
    kinds = {"html": "text/html", "js": "text/javascript", "css": "text/css"}
    return path.read_bytes(), kinds[match.group(2)] + "; charset=utf-8"


# -------------------------------------------------- dashboard services ---
# Things only the dashboard knows (the live worker state…), offered to features: provide() in macenc_web,
# service() in a feature. Outside the dashboard, service() gives the fallback.
_services = {}


def provide(name, function):
    _services[name] = function


def service(name, fallback=None):
    function = _services.get(name)
    return function() if function else fallback


# ------------------------------------------------------------------ jobs ---
def run_jobs_forever(log=print):
    """Run in a thread by the dashboard: every feature job, each every `every` seconds (first run after
    one interval), one at a time. An error is logged and the job tried again next time."""
    last_run = {}
    while True:
        for feature in all_features().values():
            for job in feature.jobs:
                key = f"{feature.name}.{job['name']}"
                last_run.setdefault(key, time.time())
                if time.time() - last_run[key] >= max(30, int(job.get("every", 300))):
                    last_run[key] = time.time()
                    try:
                        job["run"]()
                    except Exception:
                        log(f"feature job {key} failed:\n{traceback.format_exc(limit=3)}")
        time.sleep(15)
