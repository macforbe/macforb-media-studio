# macenc code map

Every file in the repository, with its job. Line counts are from 1.35.0 and only for orientation —
read the file itself; most start with a plain-English docstring.

## Core

| File | Lines | Job |
|---|---|---|
| `macenc_core.py` | ~1400 | **The heart.** `VERSION` (the only place the version lives), `DEFAULTS` + `load_config()`, the data-folder logic + `DATA_ITEMS`, the SQLite queue and scan history (`db()`), folder scanning, `pick`, `quality`, per-kind settings (`kind_of`, `config_for`: TV may have its own, 1.45.0), the CPU-only music worker (`CPU_WORKER_ID`, `worker_is_cpu`, `has_cpu_worker`: it alone gets music, 1.46.0), audio formats (`AUDIO_CODECS`, `lossless_conversion`), worker env, Plex refresh, and the CLI the shell scripts call. Read its module docstring first. |
| `macenc_features.py` | ~260 | The plug-in system: `Feature` base class, loads `features/*.py`, draws settings fields, routes, tabs, jobs, and dispatches hooks. |
| `macenc_security.py` | ~590 | Login (single user), sessions/cookies, 2FA (TOTP), captcha, CSRF, security log, CrowdSec/fail2ban integration, IP handling. |
| `macenc_library.py` | ~380 | Library scanning beyond the queue: titles, seasons/episodes, what feeds the Movies/TV tabs and details pages. |
| `macenc_guard.py` | ~120 | GPU heat guard: pause at 85 °C (configurable), resume at 75 °C. |
| `macenc_power.py` | ~190 | Electricity cost estimate per encode (watts, price), shown on the dashboard. |
| `macenc_stats.py` | ~70 | Space-saved statistics used by the Stats feature. |
| `macenc_backup.py` | ~75 | Nightly backup of the data folder. |
| `macenc_doctor.py` | ~360 | `mediaenc doctor`: checks the install end to end and prints what to fix. |
| `macenc_move_data.py` | ~190 | `mediaenc move-data`: move the data folder, updating the pointer file. |
| `macenc_requirements.py` | ~150 | `macenc_requirements` / Requirements page: checks GPU, drivers, ffmpeg, disk space. |
| `macenc_guides.py` | ~250 | Install guides for the optional apps (Radarr, Sonarr, Bazarr, Plex, …). |
| `macenc_ai.py` | ~370 | "Ask AI": talks to any OpenAI-compatible local endpoint (llama.cpp, Ollama, Strata…). Optional. |

## The encode pipeline

| File | Lines | Job |
|---|---|---|
| `encode.sh` | ~460 | **The worker loop**: pick → check → NVENC encode → verify → replace → notify. With `CPU_ONLY=1` (the CPU music worker, 1.46.0) it uses no GPU and only encodes music. Run as `media-encode@<worker>.service`. Never edit in place — write a new copy and `mv`. |
| `check.py` | ~125 | Is this file worth encoding? (skip DV/AV1/SD/theater cams, already-small files, etc.) |
| `streams.py` | ~115 | Choose audio/subtitle tracks: English + original language, lossless → EAC3/AAC. |
| `quality_check.py` | ~75 | Post-encode quality gate. |
| `media_report.py` | ~350 | Builds the report shown after an encode (settings used, sizes, verification). |
| `audio_shrink.py` | ~140 | Audio-only shrink for already-small HEVC files (feature `keep_originals` era, settings-controlled). |
| `after_encode.py` | ~25 | Small dispatcher called after each encode (feature hooks `after_encode`). |
| `arr-hook.sh` | ~30 | Radarr/Sonarr custom-repository hook: drops new paths into `queue/`. |

## Radarr/Sonarr integration

| File | Job |
|---|---|
| `arr_notify.py` | Sends notifications (and webhooks) about encodes and failures. |
| `arr_upgrades.py` | Flips a title's "monitored" flag in Radarr when it is good enough (never deletes). |
| `arr_popularity.py` | IMDb-votes rule deciding which blockbusters get 4K / Best quality. |
| `arr_extras.py` | Extra Radarr/Sonarr data (collections, studios) used on details pages. |

## Web dashboard

| File | Job |
|---|---|
| `web/macenc_web.py` | The whole server: stdlib `http.server`, routes, API, auth wiring, `BRAND_FILES` (add new brand files here), settings pages read/saved by element id. |
| `web/index.html` | The single-page front end (hash routes, one tab per feature). Element ids must stay unique. |
| `web/brand/` | The fixed brand: blue→green film-frame logo, icons, favicon. |
| `web/features/*.html/.js/.css` | Optional dashboard tabs belonging to a feature (details, events, stats, search, new, legal-page, local_posters, gpu_schedule, music). |

## Features (plug-ins, loaded by `macenc_features.py`)

| File | What it does |
|---|---|
| `features/alerts.py` | Notifications: bell, browser pop-ups, webhook (Discord/ntfy/Home Assistant). |
| `features/api_access.py` | Read-only API token: `/api/v1/status`, `/stats`, `/events`. |
| `features/bazarr.py` | Bazarr connection check + On/Off switch. |
| `features/compare.py` | Before/after picture slider on the details page. |
| `features/details.py` | The Apple-TV-style title details page (movies + shows, history, actions). |
| `features/events.py` | Event log page and feed behind the notifications. |
| `features/gpu_schedule.js/.py` | Quiet hours: pause GPUs during set hours. |
| `features/health.py` | GPU health card (temperature, driver errors). |
| `features/keep_originals.py` | The optional safety net: move originals to `.macenc-originals`, keep 14 days, restore/re-encode. |
| `features/legal.py` | Public /privacy, /cookies, /terms pages. |
| `features/local_posters.py` | Posters without Radarr/Sonarr: local artwork, MKV/MP4 covers, TMDB, or a frame from the video. |
| `music_library.py` | Music library (1.47.0): the music folders as artists → albums → songs (`artists_list`, `albums_list`, `songs_list`) and their thumbnails in `<data>/music-art/` (`art_file`: album folder → Lidarr → embedded cover → MusicBrainz/Cover Art Archive). Used by features/music.py `/api/music/library` and `/api/music/art`. |
| `features/music.py` | Music (1.43.0): music folders scanned like movies/TV, re-encoded on the CPU to the format, bitrate, sample rate, channels and FLAC level picked on Settings → Encoding → Music (Opus 192k by default; core.music_args builds the ffmpeg options, 1.45.0), optional read-only Lidarr connection, the "Music" tab. |
| `features/new.py` | The "New" tab: recently added movies/shows. |
| `features/reencode_check.py` | Re-encode detection (1.38.0): bits per pixel + the encoder name in the file's metadata + bytes per second of runtime, through the "exclude" hook. Warn-only by default. |
| `features/plex_schedule.py` | When Plex analyses new files (default 2–7 am, one at a time). |
| `features/search.py` | Ctrl+K search across titles, pages, settings and actions. |
| `features/self_update.py` | Updates (1.39.0, 1.40.0): the Updates card on the About page — check the repository for a newer version, read what's new, update or go back to an older release, restart. Optional automatic updating, only while no GPU is encoding. Looks for updates through git when this is a clone, and over plain HTTPS from GitHub otherwise; an unzipped install is updated by downloading the release tarball, checking it and swapping the program files. |
| `features/speed.py` | NVENC preset choice (Faster p3 / Balanced p5 / Slowest p7). |
| `features/stats.py` | Stats page: space saved per folder/GPU/day, forecast, CSV export. |
| `features/themes.py` | The Themes setting (1.37.0): ten built-in looks + user-uploaded themes (`DATA/themes/`), `/api/themes*` routes. Its CSS is `web/features/themes.css`. |
| `features/title_quality.py` | Per-title quality choice (Best / Normal / Smaller / Never encode). |
| `features/README.md` | Template + how-to for adding a new feature. |

## Scripts

| File | Job |
|---|---|
| `mediaenc` | The user CLI: status/start/stop/pause/add/scan/report/doctor/move-data. |
| `install.sh` | Requirements check, systemd user services, linger, first-run login page. |
| `uninstall.sh` | Removes the services (keeps data). |
| `make-release.sh` | Builds `dist/macenc-<version>.tar.gz` from `FILES`; new files must be added; refuses secrets. |
| `systemd/*.in` | `macenc-web.service`, `media-encode@.service`, `media-encode-scan.{service,timer}` templates; `install.sh` fills in paths. |

## Not code

| File | What |
|---|---|
| `CHANGELOG.md` | Every release, newest first, plain English. Add an entry with every version bump. |
| `README.md` | User-facing intro and install guide. |
| `AGENTS.md` | Pointer to the shared AI notes (`macforbe/ai-agent-notes`, folder `macenc/`). |