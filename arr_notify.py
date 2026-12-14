#!/usr/bin/env python3
"""After a file is replaced, ask Radarr/Sonarr to rescan that movie/series so
they show the new size/codec. Silent no-op if they aren't set up.

Settings: config.json -> arr (Settings page → Radarr / Sonarr):
  radarr/sonarr: url and API key; or config_dir = the folder holding radarr/config.xml
  and sonarr/config.xml (the keys are read from there).
Paths inside the arr containers are translated with pathmap.conf.

Usage: arr_notify.py /host/path/to/file.mkv
"""
import json, os, re, sys, urllib.request

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import macenc_core as core  # noqa: E402

APPS = {  # app -> (list endpoint, command, id field)
    "radarr": ("movie", "RescanMovie", "movieId"),
    "sonarr": ("series", "RescanSeries", "seriesId"),
}


def to_container(host_path):
    """Reverse pathmap.conf: /mnt/extmovies/x -> /extmovies/x"""
    for container_prefix, host_prefix in core.pathmap():
        if host_path.startswith(host_prefix + "/"):
            return container_prefix + host_path[len(host_prefix):]
    return host_path


def api_key(cfg, app):
    if cfg["arr"][app]["api_key"]:
        return cfg["arr"][app]["api_key"]
    if cfg["arr"]["config_dir"]:
        try:
            match = re.search(r"<ApiKey>([^<]+)</ApiKey>", open(f"{cfg['arr']['config_dir']}/{app}/config.xml").read())
            return match.group(1) if match else None
        except OSError:
            return None
    return None


def call(url, key, path, body=None):
    request = urllib.request.Request(
        f"{url.rstrip('/')}/api/v3/{path}",
        data=json.dumps(body).encode() if body else None,
        headers={"X-Api-Key": key, "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read() or b"null")


def main():
    cfg = core.load_config()
    path = to_container(sys.argv[1])
    for app, (list_endpoint, command, id_field) in APPS.items():
        key, url = api_key(cfg, app), cfg["arr"][app]["url"]
        if not key or not url:
            continue
        try:
            items = call(url, key, list_endpoint)
        except Exception:
            continue
        for item in items:
            item_folder = (item.get("path") or "").rstrip("/") + "/"
            if path.startswith(item_folder):
                call(url, key, "command", {"name": command, id_field: item["id"]})
                print(f"{app}: rescan requested for {item.get('title')}")
                return


def notify_many(host_folders):
    """Ask Radarr/Sonarr to rescan each movie/series containing one of these folders (one request each)."""
    cfg = core.load_config()
    wanted = [to_container(f).rstrip("/") + "/" for f in host_folders]
    messages = []
    for app, (list_endpoint, command, id_field) in APPS.items():
        key, url = api_key(cfg, app), cfg["arr"][app]["url"]
        if not key or not url or not wanted:
            continue
        try:
            items = call(url, key, list_endpoint)
        except Exception as e:
            messages.append(f"{app}: can't reach it ({e})")
            continue
        for item in items:
            item_folder = (item.get("path") or "").rstrip("/") + "/"
            if any(wanted_folder.startswith(item_folder) for wanted_folder in wanted):
                try:          # one failed request shouldn't stop the others
                    call(url, key, "command", {"name": command, id_field: item["id"]})
                    messages.append(f"{app}: rescan requested for {item.get('title')}")
                except Exception as e:
                    messages.append(f"{app}: rescan of {item.get('title')} failed ({e})")
    return messages


if __name__ == "__main__":
    main()
