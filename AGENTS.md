# Notes for AI agents and developers

Python standard library, bash and ffmpeg only (no pip, Node or Docker). Work on a branch such as `ai/<topic>`; the owner merges.

## Where things are
| File | Job |
|---|---|
| `macenc_core.py` | version, `DEFAULTS`, data folder, database, scans, picking the next file |
| `encode.sh` | the worker loop: pick → check → ffmpeg → verify → replace → notify |
| `web/` | dashboard: `macenc_web.py` (server, API, login), `index.html`, `app.js`, `app-head.js`, `app.css` |
| `features/`, `web/features/` | plug-ins, one file per feature; how-to and template in `features/README.md` |
| `check.py`, `streams.py`, `quality_check.py` | worth encoding?, audio and subtitle tracks, quality gate |
| `arr_*.py`, `macenc_library.py` | Radarr, Sonarr and Plex |
| `macenc_{security,guard,doctor,backup,ai}.py` | login and 2FA, heat guard, health check, backups, Ask AI |
| `tests/` | unit tests, also run by CI |

## Rules
1. Every change: raise `VERSION` in `macenc_core.py` and add a plain-English entry at the top of `CHANGELOG.md` (the updater shows it).
2. Never edit `encode.sh` in place, running workers read it: write a copy and `mv` it over.
3. New features are plug-ins in `features/`. Keep their top level light, because encoders load them too.
4. Data paths come only from `macenc_core`. Register new data files in `DATA_ITEMS` and new program files in `FILES` (`make-release.sh`).
5. Use `with core.db() as con:` and read results inside the block.
6. No inline scripts: the Content-Security-Policy blocks them. Element ids must be unique, settings are saved by id.
7. No personal paths, hosts, GPUs or keys in code or defaults. Plex, Radarr, Sonarr, Bazarr and AI stay optional.
8. Never test with real deletes, a live login or real media.
9. Readable names and short comments that say why.

## Check
```bash
python3 -m py_compile *.py web/*.py features/*.py && bash -n encode.sh mediaenc install.sh uninstall.sh make-release.sh arr-hook.sh && python3 -m unittest discover tests
./make-release.sh
```
