#!/usr/bin/env python3
"""Install guides for the optional apps macenc works with, and a ready-made Docker file for them.

None of these apps is required: macenc encodes the folders you give it on its own. Each app adds something
(new downloads queued at once, subtitles re-synced, Plex rescanned). The Setup wizard and the Requirements tab
show these guides; the wizard can also write a docker-compose.yml with the apps the user ticks, filled in with
their own folders, so the movie and TV paths are the same inside the containers as on this PC (no path mapping).

    python3 macenc_guides.py compose radarr sonarr     prints a compose file for those apps
"""
import os
import pwd
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import macenc_core as core  # noqa: E402

APP_FOLDER = core.APP            # program folder (arr-hook.sh)
DATA_FOLDER = core.DATA          # data folder (queue/)

# Docker itself, per Linux family (the distribution's own packages: nothing downloaded from elsewhere)
DOCKER_INSTALL = {
    "apt": "sudo apt install docker.io docker-compose-v2 && sudo systemctl enable --now docker",
    "dnf": "sudo dnf install moby-engine docker-compose && sudo systemctl enable --now docker",
    "pacman": "sudo pacman -S docker docker-compose && sudo systemctl enable --now docker",
}

# Each app: what it is, why it helps with macenc, its compose service (placeholders filled in by compose()),
# and what to do once it's running. "needs" lists the folders the service mounts.
APPS = {
    "radarr": {
        "name": "Radarr", "kind": "Movies",
        "what": "Finds and downloads movies you add, renames them and puts them in your movie folder.",
        "why": "New movies reach macenc's queue the moment they're imported, and Radarr is told about each re-encoded file.",
        "port": 7878, "link": "https://wiki.servarr.com/radarr",
        "service": """  radarr:
    image: lscr.io/linuxserver/radarr:latest
    container_name: radarr
    environment: [PUID={puid}, PGID={pgid}, TZ={tz}]
    ports: ["7878:7878"]
    volumes:
      - {apps}/radarr:/config
{movie_mounts}{download_mount}      - {macenc_data}/queue:/transcode-queue                 # macenc: new imports are queued here
      - {macenc}/arr-hook.sh:/scripts/arr-hook.sh:ro
    restart: unless-stopped
""",
        "after": [
            "Open http://this-pc:7878. Settings → General → Authentication: Forms, then a username and password.",
            "Settings → Media Management → Root Folders: add your movie folder (the same path as on this PC).",
            "Settings → Download Clients: add qBittorrent (host qbittorrent, port 8080).",
            "Settings → Connect → + → Custom Script: path /scripts/arr-hook.sh, tick On File Import and On File Upgrade → Test → Save.",
            "Settings → General → API Key: copy it into macenc (Settings → Integrations → Radarr / Sonarr).",
        ],
    },
    "sonarr": {
        "name": "Sonarr", "kind": "TV shows",
        "what": "Like Radarr, for TV shows: follows each show and downloads new episodes.",
        "why": "New episodes reach macenc's queue at once, and a whole season can be waited for before encoding.",
        "port": 8989, "link": "https://wiki.servarr.com/sonarr",
        "service": """  sonarr:
    image: lscr.io/linuxserver/sonarr:latest
    container_name: sonarr
    environment: [PUID={puid}, PGID={pgid}, TZ={tz}]
    ports: ["8989:8989"]
    volumes:
      - {apps}/sonarr:/config
{tv_mounts}{download_mount}      - {macenc_data}/queue:/transcode-queue
      - {macenc}/arr-hook.sh:/scripts/arr-hook.sh:ro
    restart: unless-stopped
""",
        "after": [
            "Open http://this-pc:8989. Settings → General → Authentication: Forms, then a username and password.",
            "Settings → Media Management → Root Folders: add your TV folder.",
            "Settings → Download Clients: add qBittorrent (host qbittorrent, port 8080).",
            "Settings → Connect → + → Custom Script: path /scripts/arr-hook.sh, tick On File Import and On File Upgrade → Test → Save.",
            "Settings → General → API Key: copy it into macenc (Settings → Integrations → Radarr / Sonarr).",
        ],
    },
    "prowlarr": {
        "name": "Prowlarr", "kind": "Search sites",
        "what": "Keeps your list of download sites (indexers) in one place and hands it to Radarr and Sonarr.",
        "why": "Not used by macenc directly; Radarr and Sonarr need it (or indexers added by hand) to find anything.",
        "port": 9696, "link": "https://wiki.servarr.com/prowlarr",
        "service": """  prowlarr:
    image: lscr.io/linuxserver/prowlarr:latest
    container_name: prowlarr
    environment: [PUID={puid}, PGID={pgid}, TZ={tz}]
    ports: ["9696:9696"]
    volumes:
      - {apps}/prowlarr:/config
    restart: unless-stopped
""",
        "after": [
            "Open http://this-pc:9696 and set a login.",
            "Indexers → Add Indexer: add the sites you use.",
            "Settings → Apps: add Radarr (http://radarr:7878) and Sonarr (http://sonarr:8989) with their API keys.",
        ],
    },
    "qbittorrent": {
        "name": "qBittorrent", "kind": "Downloads",
        "what": "Downloads what Radarr and Sonarr ask for.",
        "why": "Not used by macenc directly. Radarr and Sonarr need a download client.",
        "port": 8080, "link": "https://docs.linuxserver.io/images/docker-qbittorrent/",
        "service": """  qbittorrent:
    image: lscr.io/linuxserver/qbittorrent:latest
    container_name: qbittorrent
    environment: [PUID={puid}, PGID={pgid}, TZ={tz}, WEBUI_PORT=8080]
    ports: ["8080:8080", "6881:6881", "6881:6881/udp"]
    volumes:
      - {apps}/qbittorrent:/config
{download_mount}    restart: unless-stopped
""",
        "after": [
            "The first password is printed in the log: sudo docker logs qbittorrent. Log in at http://this-pc:8080 and change it.",
            "Options → Downloads → Default Save Path: your downloads folder (the same path as on this PC).",
            "Think about a VPN for downloads; that depends on your country and what you download.",
        ],
    },
    "bazarr": {
        "name": "Bazarr", "kind": "Subtitles",
        "what": "Downloads missing subtitles for everything in Radarr and Sonarr, in the languages you choose.",
        "why": "After each re-encode macenc asks it to rescan the title and re-sync its subtitles to the new file.",
        "port": 6767, "link": "https://wiki.bazarr.media/",
        "service": """  bazarr:
    image: lscr.io/linuxserver/bazarr:latest
    container_name: bazarr
    environment: [PUID={puid}, PGID={pgid}, TZ={tz}]
    ports: ["6767:6767"]
    volumes:
      - {apps}/bazarr:/config
{movie_mounts}{tv_mounts}    restart: unless-stopped
""",
        "after": [
            "Open http://this-pc:6767 → Settings → General → Security: Authentication Forms, a username and password.",
            "Settings → Radarr and Sonarr: address radarr / sonarr, ports 7878 / 8989, their API keys.",
            "Settings → Languages: make a language profile and set it as the default. Settings → Providers: add a few (OpenSubtitles.com needs a free account).",
            "Copy Bazarr's API key (Settings → General) into macenc (Settings → Integrations → Bazarr), then switch it on.",
        ],
    },
    "plex": {
        "name": "Plex Media Server", "kind": "Watching",
        "what": "Streams your movies and shows to TVs, phones and browsers.",
        "why": "macenc tells Plex to rescan just the changed folder after each encode, re-finds intro/credit markers, "
               "and can pause an encode while Plex transcodes on the same GPU.",
        "port": 32400, "link": "https://www.plex.tv/media-server-downloads/",
        "service": """  plex:
    image: lscr.io/linuxserver/plex:latest
    container_name: plex
    network_mode: host                                 # Plex finds your TVs and phones on the home network this way
    environment: [PUID={puid}, PGID={pgid}, TZ={tz}, VERSION=docker]
    volumes:
      - {apps}/plex:/config
{movie_mounts}{tv_mounts}    restart: unless-stopped
""",
        "after": [
            "Simplest is Plex's own package for your Linux (plex.tv → Downloads); the Docker version above works too, "
            "but GPU transcoding inside Docker needs the NVIDIA Container Toolkit.",
            "Open http://this-pc:32400/web, sign in, and add your movie and TV folders as libraries.",
            "In macenc: Settings → Integrations → Plex → Sign in with Plex.",
        ],
    },
    "flaresolverr": {
        "name": "FlareSolverr", "kind": "Helper",
        "what": "Gets Prowlarr past Cloudflare checks on some download sites.",
        "why": "Not used by macenc. Only needed if Prowlarr shows Cloudflare errors for a site.",
        "port": 8191, "link": "https://github.com/FlareSolverr/FlareSolverr",
        "service": """  flaresolverr:
    image: ghcr.io/flaresolverr/flaresolverr:latest
    container_name: flaresolverr
    environment: [TZ={tz}]
    restart: unless-stopped
""",
        "after": ["In Prowlarr: Settings → Indexers → + → FlareSolverr, host http://flaresolverr:8191, tag flaresolverr; "
                  "add that tag to the sites that need it."],
    },
}


def owner_ids():
    """User and group id of the person running macenc: the containers write files as them."""
    return os.getuid(), os.getgid()


def timezone():
    try:
        return open("/etc/timezone").read().strip() or "UTC"
    except OSError:
        try:
            return subprocess.run(["timedatectl", "show", "-p", "Timezone", "--value"],
                                  capture_output=True, text=True, timeout=5).stdout.strip() or "UTC"
        except (OSError, subprocess.SubprocessError):
            return "UTC"


def default_apps_folder():
    """Where the apps keep their settings: next to macenc's folder, never inside a movie folder."""
    return os.path.join(os.path.dirname(str(APP_FOLDER)), "media-apps")


def _mounts(folders):
    # the same path inside the container as on this PC, so nothing has to be translated
    return "".join(f"      - {folder}:{folder}\n" for folder in folders)


def compose(app_ids, apps_folder=None, downloads=None, cfg=None):
    """A docker-compose.yml with the chosen apps, filled in with this PC's folders."""
    cfg = cfg or core.load_config()
    chosen = [app_id for app_id in APPS if app_id in app_ids]
    if not chosen:
        raise ValueError("Tick at least one app.")
    apps_folder = (apps_folder or default_apps_folder()).rstrip("/")
    watch = cfg["watch_folders"]
    puid, pgid = owner_ids()
    values = {
        "puid": puid, "pgid": pgid, "tz": timezone(), "apps": apps_folder, "macenc": str(APP_FOLDER), "macenc_data": str(DATA_FOLDER),
        "movie_mounts": _mounts(watch.get("movies", [])) or "      - /path/to/movies:/path/to/movies   # your movie folder\n",
        "tv_mounts": _mounts(watch.get("tv", [])) or "      - /path/to/tv:/path/to/tv   # your TV folder\n",
        "download_mount": _mounts([downloads]) if downloads else "      - /path/to/downloads:/path/to/downloads   # your downloads folder\n",
    }
    user = pwd.getpwuid(puid).pw_name if puid else "you"
    header = (f"# Made by macenc's Setup wizard for {', '.join(APPS[a]['name'] for a in chosen)}.\n"
              f"# Each app keeps its settings in {apps_folder}/<app>. Delete an app's block to leave it out.\n"
              f"# Containers write files as {user} ({puid}:{pgid}). Start: sudo docker compose up -d   (in this folder)\n\n")
    return header + "services:\n" + "\n".join(APPS[app_id]["service"].format(**values) for app_id in chosen)


def save_compose(folder, app_ids, apps_folder=None, downloads=None):
    """Write docker-compose.yml into a folder the user picked. Never overwrites an existing one."""
    folder = os.path.realpath(os.path.expanduser(folder or ""))
    if not os.path.isdir(folder):
        raise ValueError("Pick an existing folder for the Docker file (Browse…).")
    target = os.path.join(folder, "docker-compose.yml")
    if os.path.exists(target):
        target = os.path.join(folder, "docker-compose.macenc.yml")
        if os.path.exists(target):
            raise ValueError(f"{folder} already has a docker-compose.yml and a docker-compose.macenc.yml; pick another folder.")
    with open(target, "w") as handle:
        handle.write(compose(app_ids, apps_folder, downloads))
    return target


def guides():
    """Everything the page needs to show the guides."""
    return {"apps": [{"id": app_id, **{k: v for k, v in app.items() if k != "service"}} for app_id, app in APPS.items()],
            "docker": DOCKER_INSTALL, "apps_folder": default_apps_folder()}


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "compose":
        print(compose(sys.argv[2:]))
    else:
        print(__doc__)
