# Developing macenc

How to test, release and safely change macenc. The 18 must-follow rules live in the shared AI
notes (`macforbe/ai-agent-notes`, folder `macenc/rules.md`); this page covers the day-to-day
workflow around them.

## Testing without a live install

There is no test suite runner here; the live install is not in this repository. Minimum checks
before committing:

```bash
python3 -m py_compile *.py web/*.py features/*.py   # every Python file
bash -n encode.sh mediaenc install.sh uninstall.sh make-release.sh arr-hook.sh
```

Behaviour testing happens on the author's PC (and on a fresh install from `dist/` in a scratch
folder with `MACENC_UNIT_DIR`/`MACENC_BIN_DIR` set and a different `--port`, pointing the backup
folder away from the real one). Never test by deleting real media; no delete requests to the real
Radarr/Sonarr.

## Every change is a release

1. Bump `VERSION` in `macenc_core.py` — middle number for features, last number for fixes.
2. Add a plain-English entry at the top of `CHANGELOG.md`.
3. `./make-release.sh` → builds `dist/macenc-<version>.tar.gz`; delete the previous tarball.
4. New files? Add them to `FILES` in `make-release.sh` (and `DATA_ITEMS` in `macenc_core.py`
   for data files; `BRAND_FILES` in `web/macenc_web.py` for brand files). `features/` and
   `web/features/` are packaged automatically.

## Before big edits

Back the file up: `cp file file.bak-YYYY-MM-DD` (b, c… for repeats the same day).

## The rules that bite

- **`encode.sh`**: never edit in place. Write a new copy, `mv` over it. Workers read it as they run.
- **Secrets**: never print `config.json`, `web/auth.json` or `keys/` contents; never in commits,
  chat or releases (`make-release.sh` aborts if it finds any).
- **Data paths**: use `macenc_core` constants (Python) or `macenc_core.py data-dir` (bash);
  never build paths from the program folder.
- **Database**: `with core.db() as con:` and do every read inside the block.
- **Portability**: no paths, GPUs, hosts or domains of one PC in `DEFAULTS`, the AI notes or docs.
- **Optional stays optional**: Radarr, Sonarr, Prowlarr, qBittorrent, Bazarr, Plex, FlareSolverr
  and the AI helper must never become required.
- **New features are plug-ins**: one file in `features/` via `macenc_features.Feature`
  (template in `features/README.md`), not hand-wired code in `macenc_web.py`/`index.html`.
- **Readable code**: plain-English names (`movie_folder`, not `mf`); short comments that say *why*.

## Branch workflow for AI agents

Branch `ai/<topic>` off `origin/main`, commit with a plain-English message, push the branch and
tell the user. `main` is never pushed directly (a pre-push hook refuses it); the user reviews
and merges. When behaviour changes, update the matching notes in `ai-agent-notes`
(`macenc/` or `openterm/`) in the same change — that's a separate repository, so it goes on
its own branch.

## Keeping these docs current

`docs/` describes the code; when a change makes it wrong (new module, moved file, new hook),
fix the doc page in the same pull request. The version line in `docs/README.md` should name the
release the docs were checked against.