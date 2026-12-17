# The 1.37.0 plan — 14 features + a theme system

All of these are plug-ins in `features/` (rule 17: one file per feature, optional dashboard tab
in `web/features/`). They are grouped into releases so each one stays reviewable. The theme
system comes first because the light themes need a shared CSS layer that every tab benefits from.

## Release 1.37.0 — Theme system (foundation for the theme work)

New feature `themes` + a shared `themes.css` that `web/index.html` loads.

- **Settings → Appearance**: a theme picker (select field), "follow the system" (prefers-color-scheme),
  and an accent-colour override. Saved in `config.json` under `themes`, applied to every page
  (the theme choice is display data like the cookie-notice choices, so it may live in the browser —
  but a server-side default keeps it consistent on every device; do both: browser saves override).
- **Ships with**: `apple-tv` (the current look, now the default) and `light` (a proper light mode —
  the current CSS is dark-only, `color-scheme: dark` is hard-coded).
- Every theme is a set of CSS custom properties (`--bg`, `--panel`, `--line`, `--accent`, …)
  applied under `<html data-theme="…">`. New themes later = one CSS block, no JS changes.

## Release 1.38.0 — More themes (the fun batch)

Each theme is a CSS block + a small preview swatch on the picker. Planned list:

| Theme | Look |
|---|---|
| `macos-sonoma` | Light/dark macOS: window chrome, traffic-light dots on cards, SF-ish spacing, translucent sidebar menu |
| `windows11` | Mica/acrylic: frosted panels, rounded corners, Fluent icons, blue accent, Segoe-like type |
| `linux-gnome` | Adwaita/Yaru: flat dark grey, orange accent, square-ish corners, GNOME header-bar style |
| `android14` | Material You: dynamic-colour feel (user picks the hue), pill buttons, tonal surfaces |
| `roku` | Home-screen vibe: deep charcoal, big rounded tiles, bright accent row, "live rail" styling for the waiting list |
| `webos` | LG webOS: curved-glass panels, touch-oriented big targets, magic-remote focus rings |
| `vaporwave` | Cool theme: sunset gradient backdrop (pink/purple/cyan), retro grid, glow shadows — the "fun" one |
| `matrix` | Cool theme: near-black + phosphor green, monospace accents, scanline hint |

(Names/looks adjustable at review time — the point is the *system*, plus 2 cool ones.)

## Release 1.39.0 — Encoding smarter

| Feature | File | What it does |
|---|---|---|
| Re-encode detection | `reencode_check.py` | Hook `exclude`: flags files that look already-encoded (bitrate implausibly low for resolution, x265/x264 in metadata, tiny size for runtime). Configurable: skip / warn-only. Shows *why* on the details page. |
| Size-target presets | `size_target.py` | Hook `encode_quality`: "I want ≤ N GB" → computes CQ/preset caps to hit it; learns from past encodes of the same resolution (a small JSON in the data folder). |
| Queue priorities | `queue_priority.py` | New tab "Priority queue": drag to reorder, "encode these now" jumps ahead of the backlog. Uses a new hook or a small `macenc_core` addition (pick respects a priority table). |

## Release 1.40.0 — Library & Plex hygiene

| Feature | File | What it does |
|---|---|---|
| Orphan finder | `orphans.py` | Lists watch-folder files Radarr/Sonarr don't know and Plex can't match; suggests renaming to the arr format. Never renames without a click. |
| Duplicate finder | `duplicates.py` | Same movie in two places (TMDB id / size+duration match); offers "keep the encoded one" as a *suggested* delete (rule 6: never auto-delete). |
| Plex transcode report | `plex_transcodes.py` | Job: asks Plex what's transcoding now and for the last 7 days; tab shows "these titles still transcode → encode them next" with one-click "encode next". |

## Release 1.41.0 — Monitoring & peace of mind

| Feature | File | What it does |
|---|---|---|
| Trends dashboard | `trends.py` | Weekly/monthly charts: files encoded, avg savings %, failures by cause, GPU hours. Extends the existing stats feature's data. |
| Smart alerts | `smart_alerts.py` | Uses the alerts feature's webhook plumbing: GPU offline > 30 min, a file failed 3×, temp disk nearly full, backup failed. Each toggleable. |
| Backup verification | `backup_verify.py` | Monthly: verify the latest backup (list contents, checksum the DB), report integrity through the alerts webhook. |

## Release 1.42.0 — Quality of life

| Feature | File | What it does |
|---|---|---|
| Savings simulator | `simulate.py` | "What would this save?": pick a folder/library → estimate GB saved + GPU hours from the stats model, before committing. |
| Growth nudge | `growth_watch.py` | "Your TV folder grew 200 GB this month, 40 files queued" — weekly nudge through the alerts webhook. |
| Season-pack encode | `season_pack.py` | One click: queue a whole season with top priority (builds on the existing "encode waiting episodes"). |

## Rules we follow throughout

1. Every change: version bump + CHANGELOG entry + `./make-release.sh` (rule 1).
2. New features are plug-ins (rule 17); built-in rewiring only where a hook doesn't exist yet
   (queue priority may need a tiny core addition — flag it at review).
3. No secrets in code or docs (rule 5); portable defaults (rule 15); everything optional (rule 16).
4. Plain-English names and *why* comments (rule 7); `with core.db() as con:` for DB work (rule 8).
5. Data-folder paths via `macenc_core` constants; new data files in `DATA_ITEMS` (rule 18).
6. Dashboard element ids stay unique (rule 11/12); brand files registered in `BRAND_FILES`.

## Status

- [x] 1.36.0 — docs/ (merged? branch `ai/docs` awaiting review)
- [ ] 1.37.0 — theme system + light theme
- [ ] 1.38.0 — theme pack
- [ ] 1.39.0 — encoding smarter
- [ ] 1.40.0 — library & Plex
- [ ] 1.41.0 — monitoring
- [ ] 1.42.0 — quality of life