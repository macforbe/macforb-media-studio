# Adding a feature to macenc

A feature is **one Python file in this folder** (plus, if it has a tab, up to three page files in
`web/features/`). macenc finds it when the dashboard (re)starts and connects every part by itself:
there's no list to edit in `macenc_web.py`, `index.html`, `macenc_core.py` or the Settings code.

| You write | macenc does |
|---|---|
| `settings="mine"`, `defaults={...}` | adds the `mine` section to config.json with these defaults |
| `fields=[...]` | draws a Settings card, saves and checks each value by its type, hides secrets |
| `get={"/api/mine": fn}`, `post={...}` | web routes, only for logged-in users |
| `tab={"label": "Mine", "after": "dash"}` + `web/features/mine.html/.js/.css` | a dashboard tab |
| `jobs=[{"name": "sync", "every": 600, "run": fn}]` | runs `fn()` every 10 minutes in the dashboard |
| `hooks={"after_encode": fn}` | called after every encode replaced a file |
| `hooks={"requirements": fn}` | adds lines to the Requirements page |
| `hooks={"keep_original": fn}` | asked before an original is deleted; return where you moved it (`keep_originals.py`) |
| `hooks={"before_replace": fn}` | called with the encode and the original side by side, just before the swap (`compare.py`) |
| `hooks={"hold_worker": fn}` | a reason to pause a GPU now, checked every 15 s (`gpu_schedule.py`) |
| `hooks={"file_poster": fn}` | a poster for a file Radarr/Sonarr have none for: return a query like `local=KEY` for `/api/poster` (`local_posters.py`) |
| `return Raw(bytes, "image/jpeg")` from a route | a picture or file instead of JSON (`compare.py`, `stats.py`) |
| `toggle=fn` | the on/off switch of its Requirements line (`toggle={"setting": "<name>", ...}`) |

Files starting with `_` are ignored (handy to switch a feature off). A feature that fails to load is
left out and its error is shown in `/api/features` (`errors`), so one bad file never stops macenc.
**Feature files load in every macenc process, encoders too: keep the top level light** and import
big modules inside functions.

Look at `new.py` (a tab, a route, a setting) and `bazarr.py` (a settings card with a secret, hooks,
a Requirements switch) for real examples.

## Template: `features/mine.py`

```python
"""What this feature does, in one or two plain sentences."""
from macenc_features import Feature


def api_mine(query):
    """GET /api/mine?x=1 → JSON. query is {name: [values]}. raise ValueError("plain English") → error 400."""
    import macenc_core as core
    cfg = core.load_config()
    return {"hello": cfg["mine"]["greeting"]}


def save_mine(body):
    """POST /api/mine/save with JSON body → JSON."""
    return {"message": "Saved."}


def every_ten_minutes():
    pass                                     # background job, runs inside the dashboard


def after_encode(path, cfg):
    return [f"mine: {path} was encoded"]     # lines for encode.log


FEATURE = Feature(
    name="mine", title="My feature",          # name = this file's name; title = the Settings card's heading
    description="Shown under the heading on the Settings card.",
    settings="mine", defaults={"enabled": False, "greeting": "hi", "url": "", "api_key": "", "every": 10},
    fields=[                                  # types: bool, text, url, secret, int, select, folder
        {"key": "enabled", "type": "bool", "label": "Turn it on", "switch": True,   # switch: a big On/Off switch, saves at once
         "on": "On: what happens now.", "off": "Off: what happens now."},
        {"key": "greeting", "type": "select", "label": "Greeting", "options": [["hi", "Hi"], ["hello", "Hello"]]},
        {"key": "url", "type": "url", "label": "Address", "placeholder": "http://127.0.0.1:1234"},
        {"key": "api_key", "type": "secret", "label": "API key", "help": "Leave empty to keep the saved key."},
        {"key": "every", "type": "int", "min": 1, "max": 60, "label": "Minutes between checks"},
    ],
    settings_page="integrations",             # library, encoding, gpus, integrations, notify, power, general, security
    get={"/api/mine": api_mine}, post={"/api/mine/save": save_mine},
    tab={"label": "Mine", "after": "dash"},   # top-level feature tabs land together on the right of the nav row, in feature-list order;
                                             # or {"label": "Mine", "parent": "media"} to sit under the Media parent, with Movies/TV/Music
    jobs=[{"name": "check", "every": 600, "run": every_ten_minutes}],
    hooks={"after_encode": after_encode},
)
```

## Its tab: `web/features/mine.html`, `mine.js`, `mine.css`

`mine.html` is one `<main>` (it's hidden and shown for you). `mine.js` runs once after the page has
loaded it and can use the page's helpers (`$`, `esc`, `api`, `toast`, `gb`, `dur`, `shortDur`,
`clockTime`, `fromNow`, `thumb`, and `settings` once the Settings page has loaded):

```js
macenc.tab("mine", {
  async open() { const d = await api("/api/mine"); $("mineOut").textContent = d.hello; },
  close() {},
});
```

Use ids that start with your feature's name (`mineOut`): element ids must be unique on the page.

## After adding a feature
1. Restart the dashboard: `systemctl --user restart macenc-web`.
2. Add the files to `FILES` in `make-release.sh` (the whole `features/` and `web/features/` folders are
   already included) and raise the version (rules.md).

- `custom_card=True` (1.48.0): the feature gets a settings card even with no fields; the page draws its contents itself (API access's token list, `apiTokens` in web/index.html).
