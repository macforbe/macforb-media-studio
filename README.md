# macenc — GPU re-encoder for a home media library

> For developers and AI agents: [AGENTS.md](AGENTS.md)

macenc makes a movie and TV library take far less disk space without changing what you see.
It re-encodes large files to HEVC (H.265) on NVIDIA GPUs, keeps the resolution, HDR and the
English/original-language audio, checks every result, and only then replaces the original.
A web dashboard shows progress, GPU temperatures, space saved and electricity cost.

> **It replaces your original files.** A result is only kept if its length matches and it is at
> least 15% smaller, and the replace step is never interrupted, but keep a backup of anything you
> can't download again, and try it on one folder first.

## What you need
- Linux with systemd (Ubuntu, Debian, Fedora, Arch…), Python 3.10+
- An NVIDIA GPU (GTX 10-series or newer) with the NVIDIA driver, here or on another PC
- `ffmpeg` with NVENC (`sudo apt install ffmpeg` on Ubuntu/Debian includes it)
- A fast drive with ~60 GB free for temporary files
- Optional: Plex, Radarr/Sonarr, a local AI server (llama.cpp, Ollama…), SearXNG

The dashboard's **Requirements** page (or `python3 macenc_requirements.py`) checks all of this on
your PC and shows the install command for anything missing.

## Install
Anyone can install macenc on their own Linux PC: it's free, under the [MIT License](LICENSE).
Get it with git (macenc can then update itself from its About page) or as a release file:
```bash
git clone https://github.com/macforbe/macforb-media-studio.git macenc   # or: tar xf macenc-*.tar.gz
cd macenc
./install.sh                  # checks requirements, installs the services, starts the dashboard
```
The installer sets macenc up for the Linux user who runs it: that user's own background services (systemd user
services) and the `mediaenc` command in `~/.local/bin`. It needs no root password and changes nothing for other users.
Options: `--port 8095` (dashboard port), `--check` (only check requirements), `--no-start`, `--data DIR` (where settings and data go).
To keep encoding while you're logged out: `sudo loginctl enable-linger $USER`.

Open the address it prints (e.g. `http://192.168.1.10:8095`). The **first visit creates your
login** (only allowed from your home network). Then the **Setup wizard** opens by itself (it's also the
*Setup* tab) and walks you through:
1. **Folders**: your movie and TV folders, the temp folder and the backup folder. Every folder box has a
   **Browse…** button that lists the folders on this PC (and can make a new one).
2. **GPUs**: tick the cards that should encode.
3. **Apps you have** (all optional): Radarr, Sonarr, Bazarr addresses and keys, and Sign in with Plex.
4. **Install apps** (all optional): tick Radarr, Sonarr, Prowlarr, qBittorrent, Bazarr, Plex or FlareSolverr
   and macenc writes a `docker-compose.yml` for them with your folders filled in (same paths inside the
   containers, macenc's queue hook already mounted). Each app has short *After it starts* steps.
5. **AI helper** (optional): a free local AI or a paid cloud one.
6. **Finish**: find the files worth shrinking, then start the GPUs.

macenc then opens in the **Simple view**: press *Try 3 files first*, compare before and after, and answer
*Looks good* or *Undo*. Nothing else is encoded until you answer. *Advanced* in the top bar opens the full dashboard.

None of the other apps is required: macenc encodes the folders you give it on its own.

## How it works
- **Queue** (new downloads, files you pick, files that changed since we encoded them) always goes
  before the **backlog** (everything else worth shrinking, in the order you choose).
- A file is encoded only if its bitrate is over 1.4× the target (4K 8–10 Mb/s, 1080p 3.5, 720p 2).
  SD, AV1 and Dolby Vision files are skipped. English, unknown and original-language (e.g. Japanese
  anime) audio is kept; lossless tracks become EAC3 5.1 / AAC 7.1.
- *Settings → Encoding / Audio / Subtitles* choose the quality preset (Balanced is recommended),
  which audio languages and formats to keep, and which subtitles.
- Each ticked GPU is a **worker** (a systemd user service) with its own Start / Pause / Stop.

## GPUs on other machines
*Settings → Machines & GPUs → Add a machine* shows step-by-step instructions: install ffmpeg on
that PC, create a `macenc` user, and add macenc's SSH key (made with one click; or install it
once with that user's password, which is never saved). The movie is copied there, encoded on its
GPU and copied back. Use wired networking.

## Radarr / Sonarr
1. *Settings → Radarr / Sonarr*: address and API key, so they rescan after each re-encode.
2. To queue new downloads straight away, mount `queue/` and `arr-hook.sh` into the containers and add
   a Custom Script connection (instructions at the top of `arr-hook.sh`). If their paths differ from
   this PC's, list them in `pathmap.conf`. Without the hook the hourly scan finds new files anyway.

The **New** tab shows what Radarr (Movies) and Sonarr (TV Shows) brought in lately: still downloading,
waiting, encoding, encoded or skipped, with about when each file reaches a GPU and how long it should take.

## Plex
*Settings → Plex → Sign in with Plex* opens plex.tv; after you sign in, macenc gets its own token
(revocable in Plex under *Authorized Devices*). *Find my servers* then lists your servers' addresses.
To paste a token by hand: in Plex Web open a movie → ⋯ → *Get Info* → *View XML*; the address ends
with `X-Plex-Token=…`. If Plex runs in Docker with different paths, list them in `pathmap.conf`.

## AI helper
*Settings → AI helper*: pick the service. Free on your own hardware: llama.cpp, Ollama, LM Studio, vLLM.
Paid per use (you need an API key and a little credit): OpenAI, Anthropic (Claude), DeepSeek, Google Gemini,
Mistral, xAI (Grok), OpenRouter, Groq. Any other OpenAI-compatible service works with Custom. The page links to
where each service gives out keys. Then *Find models*. Web search (for electricity prices) needs your own SearXNG. A cloud server receives
your questions and a settings summary.

## Security
*Settings → Security*: captcha after failed logins, trusted proxies, access/login logs
(`logs/access.log` in nginx format, `logs/auth.log`), and a CrowdSec bouncer. *Settings → Account*:
two-factor login with an authenticator app. The Security page shows ready-to-use CrowdSec, fail2ban and
ufw setups (also: `python3 macenc_security.py export <folder>` writes the files). Don't forward the
dashboard's port on your router; use a tunnel or VPN for outside access.

## Email, electricity
A daily report email through your own mail server, and time-of-day electricity prices (the AI
helper can look them up) for cost per file / day / week / total.

## Command line
```bash
mediaenc status | start | stop [--after] | pause | resume [worker]
mediaenc add <file|folder>    # queue files
mediaenc scan | rescan        # quick scan / full rescan
mediaenc queue | done | report | log
```

## Files (program folder; the data files are in the data folder)
| | |
|---|---|
| `config.json` | every setting (editable by hand; contains mail/Plex/API secrets, mode 600) |
| `macenc.db` | queue, scan cache, electricity log (SQLite) |
| `candidates.tsv`, `done.tsv`, `skipped.tsv` | backlog and results |
| `encode.log`, `report.txt` | log and full report |
| `web/auth.json` | your login (hashed password) |
| `keys/` | macenc's SSH key for other machines |

## Health and alerts
- `mediaenc doctor` checks services, GPUs and temperatures, free space, scans and queue, Radarr/Sonarr/Plex and
  recent errors, and says how to fix each problem.
- `/api/health` gives the same as ok / warn / fail for a monitor (Uptime Kuma, Home Assistant). Details need a
  login or the health token (Settings → General).
- Settings → Notifications → Alerts: an email and/or ntfy/Discord message when a GPU is paused for heat.

## Where your settings and data live
New installs keep settings and data in `~/.local/share/macenc` (or `./install.sh --data DIR`); the program folder
only holds code. Installs from before 1.26.0 keep them in the program folder. `mediaenc doctor` prints where.
To move them: stop the GPUs, then `mediaenc move-data /new/folder`.

## Adding features
Each feature is one file in `features/` (and its page files in `web/features/`); macenc connects its settings,
Settings card, routes, tab, background jobs and hooks by itself. How-to and template: `features/README.md`.

## Update / uninstall
Replace the program files with the new version and run `./install.sh` again. With a separate data folder
(new installs) nothing else is needed; keep the `data-folder` file. With data in the program folder (installs
before 1.26.0), keep `config.json`, `macenc.db`, the `.tsv` files, `web/auth.json` and `keys/`. `./uninstall.sh` stops and removes the
services and leaves your data. Version history: `CHANGELOG.md` (also on the About page).

## License
macenc is free, open-source software under the [MIT License](LICENSE): anyone may use, copy, change and share it,
as long as the copyright notice and the licence go along with it. It comes with no warranty.

---
© 2026 Macforb Studio AI Development · info@macforbe.com. Created by Claude, an AI model made by Anthropic.
