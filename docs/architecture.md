# macenc architecture

How macenc works, from a file on disk to a finished encode. Written from the code at 1.35.0;
check the files before relying on a detail.

## The big picture

```
  Radarr/Sonarr ──hook──▶ queue/ ─┐
  mediaenc add  ─────────▶ queue/ ─┤
  scan/rescan  ──────────▶ macenc.db queue + candidates.tsv (backlog)
                                   │
                                   ▼
                   ┌───────────────────────────┐
                   │  encode.sh (one per GPU)  │  pick → check → NVENC encode
                   │  worker "local" / "ccs"   │  → verify → replace → notify
                   └───────────────────────────┘
                                   │
              macenc.db (queue, scan history, events)
                                   │
                                   ▼
              web/macenc_web.py — stdlib http.server dashboard on :8095
```

macenc replaces large movie/TV files with smaller HEVC (or AV1 where a GPU supports it) encodes.
A result is only kept when the length matches, the file is at least 15% smaller and a quality
check passes; only then is the original replaced.

## Everything runs on the Python standard library

There are no pip dependencies. The only external tools are `ffmpeg` (with NVENC) and `bash`.
That keeps installation to `./install.sh` on any systemd Linux.

## The core: `macenc_core.py`

The single most important file. It owns:

- **`VERSION`** — the one place the version lives; every change bumps it plus a CHANGELOG entry.
- **`DEFAULTS` + `load_config()`** — all settings, portable defaults merged over `config.json`.
  This PC's personal values (paths, API keys, hostnames) live in `config.json`, never in DEFAULTS.
- **The data folder** (`find_data_folder()`): the program folder holds code only; settings, the
  database, logs, cache, state, keys and backups live in a data folder
  (`$MACENC_DATA`, else the `data-folder` pointer file, else `~/.local/share/macenc`).
  New data files are registered in `DATA_ITEMS` so `move-data` and backups include them.
- **The queue database** (`db()`, SQLite WAL): the encode queue, what each library file looked
  like at the last scan, and events. Access is always `with core.db() as con:`.
- **Scanning**: watch folders → queue (quick) or `candidates.tsv` backlog (full rescan).
- **`pick`** — hands the next file to a worker (queue first, then backlog), with the settings
  (`quality`, `worker-env`) the worker needs.
- Plex refresh, and a small CLI that the shell scripts call (`pick`, `add`, `scan`, `folders`,
  `quality`, `video-length`, `checked-small`, `worker-env`, `setting`, `data-dir`).

Read the docstring at the top of the file first — it is the best summary of the whole system.

## The encode worker: `encode.sh`

One `media-encode@<worker>.service` per GPU (systemd user services, templates in `systemd/`).
The worker loop is: **pick → check → encode → verify → replace → notify**.

- Checks: video length within tolerance, worth-encoding test (`check.py`), skip rules
  (Dolby Vision, AV1 sources, SD, theater recordings — see rules 9/13 in the shared notes).
- Encoding: `ffmpeg` NVENC at the CQ/bitrate that `macenc_core.py quality` returns; audio and
  subtitle selection via `streams.py`.
- Verification before replace: matching length, ≥15% smaller, `quality_check.py`.
- Before/after pictures (`after_encode.py`), the keep-originals safety net
  (`features/keep_originals.py`), Plex rescan + analyse afterwards (`after_encode.py`,
  `features/plex_schedule.py`), notifications via `arr_notify.py` and feature hooks.

**Editing rule:** never edit `encode.sh` in place — workers are reading it while they run.
Write a new copy and `mv` it over.

## The web dashboard: `web/macenc_web.py` + `web/index.html`

- Stdlib `http.server`, one process, port 8095 (configurable). Login (`web/auth.json`),
  2FA, captcha, CrowdSec/fail2ban integration (`macenc_security.py`), CSRF, sessions.
- Serves the API under `/api/*`, static brand files from `web/brand/` (the served list is the
  `BRAND_FILES` dict in `macenc_web.py` — add new brand files there), and the feature tabs.
- Element ids in `index.html` must be unique: settings are read and saved by id.
- `macenc_ai.py` powers "Ask AI" against any OpenAI-compatible local endpoint (optional).

## The feature plug-in system (`macenc_features.py` + `features/`)

Since 1.25.0, **new features are one file in `features/`** (+ optional
`web/features/<name>.html/.js/.css` tab), built on `macenc_features.Feature`:

- a settings section with defaults,
- `fields` — settings cards drawn and saved by the core,
- routes, a tab (or a hidden page), scheduled jobs, and
- hooks into the encode pipeline: `after_encode`, `requirements`, `keep_original`,
  `before_replace`, `hold_worker`, `encode_quality`, `exclude`, `file_poster`,
  `plex_analyze_wait` …

Feature files are imported by **every** process, encoders included — keep top-level code light.
Rename a feature's file to start with `_` to switch it off. Template and full how-to:
`features/README.md`. Built-in parts still on the old hand-wired style (Plex, Radarr/Sonarr,
AI, mail, power, heat, backup…) are being moved to features one release at a time.

## CLI and helpers

- `mediaenc` — the user-facing CLI: status/start/stop/pause/add/scan/report/doctor/move-data.
- `install.sh` / `uninstall.sh` — systemd user services, linger, first-run login.
- `make-release.sh` — builds `dist/macenc-<version>.tar.gz` from a fixed `FILES` list;
  `features/` and `web/features/` go in whole; refuses to package secrets.
- `macenc_doctor.py` (`mediaenc doctor`), `macenc_move_data.py` (`mediaenc move-data`),
  `macenc_backup.py` (nightly backups), `macenc_guides.py` (install guides for optional apps).

## Where data lives at runtime

| File/folder (in the data folder) | Contents |
|---|---|
| `config.json` | all settings (mode 600; holds the secrets) |
| `macenc.db` | queue, scan history, events |
| `candidates.tsv` / `done.tsv` / `skipped.tsv` / `originals.tsv` | backlog and results |
| `queue/` | inbox for hooks, `mediaenc add`, retries |
| `state/claims/` | one claim file per running worker (stale ones are cleared) |
| `cache/`, `logs/`, `tmp/`, `keys/`, `backups/`, `thumbnails/` | caches, encode log, SSH key, backups, posters |