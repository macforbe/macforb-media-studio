#!/usr/bin/env python3
"""macenc web dashboard.

Shows the encoder workers, their progress, the queue and backlog, recent results,
and CPU / RAM / GPU stats. Lets you queue a file next, reorder or remove queued
files, start / stop / pause each GPU, scan the watch folders, and change settings
(watch folders, backlog order, Plex, daily email, password). Settings live in
config.json in the install folder; the queue lives in macenc.db (SQLite).

Login: the first visit (allowed only from this PC or the home network) asks you to
create the account. The password is stored hashed (scrypt) in web/auth.json.
Only the Python standard library is used.
"""
import base64, copy, datetime as dt, hashlib, hmac, http.server, ipaddress, json, os, re, secrets
import smtplib, socketserver, ssl, subprocess, sys, threading, time, urllib.parse
from email.message import EmailMessage
from pathlib import Path

APP = Path(__file__).resolve().parent.parent      # the install folder
sys.path.insert(0, str(APP))
import macenc_core as core  # noqa: E402
import macenc_power as power  # noqa: E402
import macenc_ai as ai  # noqa: E402
import macenc_library as library  # noqa: E402
import macenc_features as features  # noqa: E402
import macenc_requirements as requirements  # noqa: E402
import macenc_security as security  # noqa: E402
import macenc_guard as guard  # noqa: E402
import macenc_stats as stats  # noqa: E402
import macenc_backup as backup  # noqa: E402
import audio_shrink  # noqa: E402
import arr_extras  # noqa: E402
import macenc_guides as guides  # noqa: E402

WEB = APP / "web"
def read_text_or_empty(path):
    """A small state file's text without spaces/newlines, or "" if it doesn't exist."""
    try:
        return path.read_text().strip()
    except OSError:
        return ""


# The app icon and logo in web/brand/, with the content type each is sent as
BRAND_FILES = {"icon.svg": "image/svg+xml", "favicon.svg": "image/svg+xml", "logo.svg": "image/svg+xml",
               "logo-on-light.svg": "image/svg+xml", "icon-180.png": "image/png", "icon-512.png": "image/png"}

# The dashboard's own files, extracted from index.html in 1.54.0 so the CSP can drop
# 'unsafe-inline' for scripts. Served before the login check, like /brand/: the login
# page itself needs them. Path -> (file under WEB/, content type). Only these files
# can be reached this way.
APP_FILES = {"/app-head.js": ("app-head.js", "text/javascript; charset=utf-8"),
             "/app.js": ("app.js", "text/javascript; charset=utf-8"),
             "/app.css": ("app.css", "text/css; charset=utf-8"),
             "/legal-page.js": ("features/legal-page.js", "text/javascript; charset=utf-8")}
STATE = core.STATE                      # in the data folder (core.DATA)
AUTH_FILE = core.AUTH_FILE              # data folder: web/auth.json
MEDIAENC = str(APP / "mediaenc")
SESSION_HOURS = 24 * 7
SCRYPT_N = 2 ** 17                     # password hashing cost for new hashes (1.48.7; was 2 ** 14)
def worker_map():
    """Worker id -> (systemd unit, label), from config.json (Settings → Machines & GPUs)."""
    cfg = core.load_config()
    return {worker_id: (worker["unit"], core.worker_label(worker_id, cfg)) for worker_id, worker in core.workers(cfg).items()}
SECRET_FIELDS = (("mail", "password"), ("plex", "token"), ("ai", "api_key"))   # + every feature's "secret" fields


# ---------------------------------------------------------------- login ---
class Accounts:
    """One account, created on first visit. Sessions live in memory."""

    def __init__(self):
        # Sessions live in macenc.db (1.48.8), so a dashboard restart does not
        # log everyone out. Only failures and the 2FA setup window stay in memory.
        self.failures = {}          # ip -> [times of failed logins]
        self.pending_2fa = {}       # session token -> (secret, expiry) while setting up 2FA
        self.lock = threading.Lock()

    @staticmethod
    def _token_hash(token):
        return hashlib.sha256((token or "").encode()).hexdigest()

    def exists(self):
        return AUTH_FILE.exists()

    def username(self):
        return json.loads(AUTH_FILE.read_text())["username"] if self.exists() else ""

    @staticmethod
    def _hash(password, salt, n=SCRYPT_N):
        # maxmem must be given: scrypt at 2 ** 17 needs 128 * n * r * p bytes
        # (33 MB), over OpenSSL's 32 MB default, which raises "memory limit exceeded".
        return hashlib.scrypt(password.encode(), salt=salt, n=n, r=8, p=1, dklen=32,
                              maxmem=128 * n * 8 * 2)

    def data(self):
        return json.loads(AUTH_FILE.read_text()) if self.exists() else {}

    def save(self, username, password):
        salt = secrets.token_bytes(16)
        data = self.data()          # keeps two-factor settings when the password changes
        data.update({"username": username, "salt": base64.b64encode(salt).decode(),
                     "hash": base64.b64encode(self._hash(password, salt)).decode(),
                     "scrypt_n": SCRYPT_N})
        self._write(data)

    def _write(self, data):
        """Save auth.json (password hash, 2FA secret): private (600) from the moment it is created."""
        AUTH_FILE.parent.mkdir(parents=True, exist_ok=True)
        temp_path = AUTH_FILE.with_name(f".auth.{os.getpid()}.{time.monotonic_ns()}.tmp")
        file_handle = os.open(temp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(file_handle, "w") as temp_file:
            temp_file.write(json.dumps(data))
        os.replace(temp_path, AUTH_FILE)

    def check(self, username, password):
        data = json.loads(AUTH_FILE.read_text())
        # Old accounts have no "scrypt_n": they were hashed at the 1.48.6 cost (2 ** 14).
        # Verify at the stored cost, then rehash at today's cost on a successful login,
        # so existing passwords keep working and get stronger by themselves. (1.48.7)
        n = int(data.get("scrypt_n") or 2 ** 14)
        good = self._hash(password, base64.b64decode(data["salt"]), n)
        if not (hmac.compare_digest(username, data["username"])
                and hmac.compare_digest(good, base64.b64decode(data["hash"]))):
            return False
        if n < SCRYPT_N:
            salt = secrets.token_bytes(16)
            data.update({"salt": base64.b64encode(salt).decode(),
                         "hash": base64.b64encode(self._hash(password, salt)).decode(),
                         "scrypt_n": SCRYPT_N})
            self._write(data)
        return True

    def _recent(self, ip, seconds):
        now = time.time()
        return [failed_at for failed_at in self.failures.get(ip, []) if now - failed_at < seconds]

    def too_many_failures(self, ip):
        return len(self._recent(ip, 300)) >= 5          # 5 tries, then 5 minutes wait

    def needs_captcha(self, ip, cfg):
        everyone = sum(len(self._recent(i, 900)) for i in list(self.failures))
        return len(self._recent(ip, 900)) >= int(cfg["security"]["captcha_after"]) or everyone >= 20

    def failed(self, ip):
        with self.lock:
            if len(self.failures) > 10000:
                self.failures.clear()
            self.failures[ip] = self._recent(ip, 900) + [time.time()]

    def succeeded(self, ip):
        self.failures.pop(ip, None)

    # two-factor login
    def twofa(self):
        return bool(self.data().get("totp_secret"))

    def check_second(self, code):
        """Authenticator code or a one-time recovery code."""
        with self.lock:
            account = self.data()
            step = security.totp_check(account["totp_secret"], code, account.get("totp_last", 0))
            if step:
                account["totp_last"] = step
                self._write(account)
                return "code"
            used_hash = security.recovery_match(code, account.get("recovery", []))
            if used_hash:
                account["recovery"].remove(used_hash)
                self._write(account)
                return "recovery"
        return ""

    def set_twofa(self, secret, hashes, last_step=0):
        account = self.data()
        account.update(totp_secret=secret, totp_last=last_step, recovery=hashes)   # the setup code can't be reused
        self._write(account)

    def clear_twofa(self):
        account = self.data()
        for k in ("totp_secret", "totp_last", "recovery"):
            account.pop(k, None)
        self._write(account)

    def new_session(self):
        token = secrets.token_urlsafe(32)
        with core.db() as con:
            con.execute("DELETE FROM sessions WHERE expires < ?", (time.time(),))   # tidy up expired ones
            con.execute("INSERT OR REPLACE INTO sessions(token_hash, expires) VALUES(?, ?)",
                        (self._token_hash(token), time.time() + SESSION_HOURS * 3600))
        return token

    def valid(self, token):
        if not token:
            return False
        try:
            with core.db() as con:
                row = con.execute("SELECT expires FROM sessions WHERE token_hash=?",
                                  (self._token_hash(token),)).fetchone()
                if row and row[0] > time.time():
                    return True
                if row:
                    con.execute("DELETE FROM sessions WHERE token_hash=?", (self._token_hash(token),))
        except Exception:
            pass                     # fail closed: a database problem must not open the dashboard
        return False

    def end(self, token=None, everyone=False):
        try:
            with core.db() as con:
                if everyone:
                    con.execute("DELETE FROM sessions")
                else:
                    con.execute("DELETE FROM sessions WHERE token_hash=?", (self._token_hash(token),))
        except Exception:
            pass                     # logout still clears the cookie; the row expires on its own


ACCOUNTS = Accounts()
CAPTCHA = security.Captcha()
BOUNCER = security.CrowdSecBouncer()


def password_problem(pw):
    return "Password: at least 10 characters." if len(pw) < 10 else ""


# --------------------------------------------------------- system stats ---
class SystemStats:
    """CPU, RAM, CPU temperature and the GPUs (this PC, and each SSH machine polled in the background)."""

    QUERY = ("--query-gpu=index,name,temperature.gpu,utilization.gpu,utilization.encoder,"
             "memory.used,memory.total,power.draw,fan.speed,uuid")

    def __init__(self):
        self.prev_cpu = None
        self.remote = {}            # machine id -> list of GPUs (empty while unreachable)
        self.lock = threading.Lock()
        threading.Thread(target=self.poll_remote, daemon=True).start()

    def cpu_percent(self):
        fields = list(map(int, open("/proc/stat").readline().split()[1:]))
        idle, total = fields[3] + fields[4], sum(fields)
        with self.lock:
            prev, self.prev_cpu = self.prev_cpu, (idle, total)
        if not prev or total == prev[1]:
            return None
        return round(100 * (1 - (idle - prev[0]) / (total - prev[1])), 1)

    @staticmethod
    def memory():
        info = {}
        for line in open("/proc/meminfo"):
            key, value = line.split(":", 1)
            info[key] = int(value.split()[0]) * 1024
        return {"used": info["MemTotal"] - info["MemAvailable"], "total": info["MemTotal"]}

    @staticmethod
    def cpu_temperature():
        for sensor in Path("/sys/class/hwmon").iterdir():
            try:
                if (sensor / "name").read_text().strip() in ("k10temp", "coretemp"):
                    return round(int((sensor / "temp1_input").read_text()) / 1000, 1)
            except OSError:
                continue
        return None

    @staticmethod
    def disks():
        drives, seen = [], set()
        for path in [core.load_config()["paths"]["temp"], str(core.DATA)] + core.watch_folders():
            try:
                usage = os.statvfs(path)
            except OSError:
                continue
            if usage.f_fsid in seen:
                continue
            seen.add(usage.f_fsid)
            drives.append({"path": path, "free": usage.f_bavail * usage.f_frsize, "total": usage.f_blocks * usage.f_frsize})
        return drives

    @staticmethod
    def parse_gpus(text, where):
        gpus = []
        number_or_none = lambda v: float(v) if re.match(r"^[\d.]+$", v) else None
        for line in text.strip().splitlines():
            fields = [x.strip() for x in line.split(",")]
            if len(fields) >= 10:
                gpus.append({"where": where[1], "machine": where[0], "index": fields[0],
                             "name": fields[1].replace("NVIDIA GeForce ", "").replace("NVIDIA ", ""),
                             "temp": number_or_none(fields[2]), "util": number_or_none(fields[3]), "encoder": number_or_none(fields[4]),
                             "mem_used": number_or_none(fields[5]), "mem_total": number_or_none(fields[6]), "power": number_or_none(fields[7]), "fan": number_or_none(fields[8]),
                             "uuid": fields[9]})
        return gpus

    def local_gpus(self):
        try:
            output = subprocess.run(["nvidia-smi", self.QUERY, "--format=csv,noheader,nounits"],
                                 capture_output=True, text=True, timeout=5).stdout
            cfg = core.load_config()
            local = next((k for k, machine in core.machines(cfg).items() if machine["type"] == "local"), "this-pc")
            return self.parse_gpus(output, (local, core.machines(cfg).get(local, {}).get("name", "This PC")))
        except Exception:
            return []

    def poll_remote(self):
        """Every 15 s ask each SSH machine for its GPU stats (unreachable ones are retried every minute)."""
        retry_at = {}
        while True:
            try:
                cfg = core.load_config()
                ssh_machines = {k: machine for k, machine in core.machines(cfg).items() if machine["type"] == "ssh"}
                for k in list(self.remote):
                    if k not in ssh_machines:
                        self.remote.pop(k)
                for k, machine in ssh_machines.items():
                    if time.time() < retry_at.get(k, 0):
                        continue
                    command = core.ssh_cmd(machine) + [f"nvidia-smi {self.QUERY} --format=csv,noheader,nounits"]
                    command[command.index("ConnectTimeout=10")] = "ConnectTimeout=4"
                    try:
                        output = subprocess.run(command, capture_output=True, text=True, timeout=10,
                                             stdin=subprocess.DEVNULL).stdout
                    except subprocess.TimeoutExpired:
                        output = ""
                    gpus = self.parse_gpus(output, (k, machine["name"]))
                    self.remote[k] = gpus
                    if not gpus:
                        retry_at[k] = time.time() + 60
            except Exception as e:
                print("gpu poll:", e, flush=True)
            time.sleep(15)

    def remote_gpus(self):
        return [gpu for gpus in list(self.remote.values()) for gpu in gpus]

    def snapshot(self):
        return {"cpu": self.cpu_percent(), "cpu_temp": self.cpu_temperature(), "cpus": os.cpu_count(),
                "memory": self.memory(), "gpus": self.local_gpus() + self.remote_gpus(), "disks": self.disks()}


STATS = SystemStats()


# ------------------------------------------------------------- encoder ---
def systemctl(*args):
    return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True).stdout.strip()


POSTER_CACHE = {}           # file path -> (time looked up, poster address query or "")


def poster_query(path):
    """'id=12' (Radarr) or 'tv=1&id=34' (Sonarr) for /api/poster, or '' when the file isn't in either, Radarr/Sonarr
    isn't set up, or thumbnails are off (Settings → Library). Looked up once an hour per file."""
    if not path or not core.load_config().get("library", {}).get("thumbnails", True):
        return ""
    cached_at, query = POSTER_CACHE.get(path, (0, ""))
    if time.time() - cached_at < 3600:
        return query
    try:
        app, item = arr_extras.find_item(path)
        query = (f"tv=1&id={item['id']}" if app == "sonarr" else f"id={item['id']}") if item else ""
    except Exception:
        query = ""
    if not query:                          # 1.34.0: not in Radarr/Sonarr → a feature may have one (features/local_posters.py)
        query = next((answer for _name, answer in features.run_hook("file_poster", path, core.load_config())
                      if isinstance(answer, str) and answer and ":" not in answer), "")
    POSTER_CACHE[path] = (time.time(), query)
    return query


class Encoder:
    """Reads the encoder's state; changes things through `mediaenc` and macenc_core."""

    def __init__(self):
        self.frame_rates = {}
        self.backlog_cache = {"at": 0, "items": []}
        self.status_cache = {"at": 0, "data": None}
        self.status_lock = threading.Lock()
        self.rescan = {"running": False}
        self.history_cache = {"at": 0, "data": None}
        self.audio_survey = {"running": False}

    def history(self):
        """Finish estimate and savings chart (macenc_stats.py); rebuilt at most every 5 minutes."""
        if time.time() - self.history_cache["at"] > 300:
            encodes = stats.finished_encodes()
            backlog_bytes = sum(item["size"] for item in self.backlog())
            audio_items = audio_shrink.candidates()
            with core.db() as con:
                scores = [{"file": row[0], "name": os.path.basename(row[0]), "method": row[1], "score": row[2],
                           "low": bool(row[3]), "kept": row[4], "at": row[5]}
                          for row in con.execute("SELECT * FROM quality_scores ORDER BY checked DESC LIMIT 200")]
                last_backup = core.meta_get(con, "last_backup")
            self.history_cache = {"at": time.time(), "data": {
                "finish": stats.finish_estimate(backlog_bytes, encodes), "chart": stats.savings_chart(12, encodes),
                "audio_only": {"files": len(audio_items), "saving": sum(item["saving"] for item in audio_items)},
                "quality": {"recent": scores[:15], "low": [score for score in scores if score["low"]],
                            "average": (sum(score["score"] for score in scores) / len(scores)) if scores else None,
                            "method": scores[0]["method"] if scores else None, "count": len(scores)},
                "backup": {"last": float(last_backup) if last_backup else None, "files": backup.backups()[:5]}}}
        return self.history_cache["data"]

    def start_audio_survey(self):
        if self.audio_survey.get("running"):
            raise ValueError("The audio check is already running.")
        self.audio_survey = {"running": True, "checked": 0, "total": None}

        def work():
            try:
                checked, found = audio_shrink.survey(lambda done_count, total: self.audio_survey.update(checked=done_count, total=total))
                self.audio_survey = {"running": False, "checked": checked, "found": found, "finished": time.time()}
                core.log_line(f"Audio check: {checked} small files looked at, {found} can save space by shrinking only the audio")
            except Exception as e:
                self.audio_survey = {"running": False, "error": f"{type(e).__name__}: {e}"}
            self.history_cache["at"] = 0
        threading.Thread(target=work, daemon=True).start()
        return "Looking for files that only need their audio shrunk. The first run takes about 10 minutes."

    def worker(self, name):
        unit, card = worker_map()[name]
        worker_state = STATE / name
        worker_settings = core.workers().get(name, {})
        info = {"name": name, "card": card, "state": "stopped", "current": None,
                "machine": worker_settings.get("machine"), "gpu_uuid": worker_settings.get("gpu_uuid", ""), "unit": unit,
                "cpu": bool(worker_settings.get("cpu")),     # the CPU-only music worker (1.46.0)
                "stop_after": (worker_state / "stop-after").exists(),
                "autostart": systemctl("is-enabled", unit) == "enabled",
                # can its GPU encode AV1 (tested when the worker starts; None = not tested yet), and the
                # codec it uses for its next file (Settings → Encoding → AV1)
                "av1": {"1": True, "0": False}.get(read_text_or_empty(worker_state / "av1")),
                "codec": core.codec_for(name),
                # paused by macenc_guard.py (GPU too hot, or Plex transcoding on it): why, in plain English
                "held": read_text_or_empty(worker_state / "held")}
        if systemctl("is-active", unit) != "active":
            return info
        pid = systemctl("show", "-p", "MainPID", "--value", unit)
        try:
            paused = open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[0] == "T"
        except OSError:
            paused = False
        info["state"] = "paused" if paused else "running"
        if (worker_state / "offline").exists():
            info["state"] = "offline"
            return info
        if (worker_state / "idle").exists():
            info["state"] = "idle"
            return info          # waiting for new files: any current.tsv left over is from the last file
        try:
            source, duration, start, resolution = (worker_state / "current.tsv").read_text().rstrip("\n").split("\t")[:4]
        except (OSError, ValueError):
            return info
        current = {"file": source, "name": os.path.basename(source), "res": resolution, "started": float(start),
               "phase": (worker_state / "phase").read_text().strip() if (worker_state / "phase").exists() else "encode"}
        if current["phase"] not in ("upload", "download", "check", "pictures"):
            current.update(self.progress(worker_state / "progress", source, float(duration)))
        current["poster"] = poster_query(source)
        info["current"] = current
        return info

    def progress(self, path, src, duration):
        try:
            text = path.read_text()[-4000:]
        except OSError:
            return {}
        last = lambda key: (re.findall(rf"^{key}=(.*)$", text, re.M) or [None])[-1]
        speed = (last("speed") or "").strip().rstrip("x")
        speed = float(speed) if re.match(r"^[\d.]+$", speed) else 0
        time_us = last("out_time_us")
        if time_us and time_us.isdigit():
            done = int(time_us) / 1e6
        else:  # some files report no time: estimate from frames vs. the source frame rate
            rate = self.frame_rate(src)
            frame, fps = last("frame"), last("fps")
            done = int(frame) / rate if rate and frame and frame.isdigit() else 0
            speed = float(fps) / rate if rate and fps and re.match(r"^[\d.]+$", fps) else speed
        size = last("total_size") or ""
        return {"percent": round(min(100, 100 * done / duration) if duration else 0, 1), "speed": round(speed, 2),
                "eta": (duration - done) / speed if speed > 0 else None,
                "size": int(size) if size.isdigit() else None}

    def frame_rate(self, src):
        if src not in self.frame_rates:
            try:
                rate_text = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                      "stream=r_frame_rate", "-of", "csv=p=0", src],
                                     capture_output=True, text=True, timeout=20).stdout.strip()
                numerator, _, denominator = rate_text.partition("/")
                self.frame_rates[src] = float(numerator) / float(denominator or 1)
            except Exception:
                self.frame_rates[src] = 0
        return self.frame_rates[src]

    def backlog(self, fresh=False):
        if fresh or time.time() - self.backlog_cache["at"] > 60:
            items = [{"file": item["path"], "name": os.path.basename(item["path"]), "res": item["res"], "hdr": item["hdr"],
                      "bitrate": item["kbps"], "size": item["size"], "claimed": item["claimed"]} for item in core.backlog()]
            self.backlog_cache = {"at": time.time(), "items": items}
        return self.backlog_cache["items"]

    @staticmethod
    def summary():
        done, skipped = core.read_done(), core.read_skipped()
        total = sum(1 for _ in core.CANDIDATES.open()) if core.CANDIDATES.exists() else 0
        # newest first; movies and TV apart from music (the dashboard shows them on their own tabs, 1.46.0)
        finished = list(done.items())[::-1]
        videos = [item for item in finished if not core.MUSIC_EXT.search(item[0])][:15]
        songs = [item for item in finished if core.MUSIC_EXT.search(item[0])][:30]
        recent = [{"name": os.path.basename(path), "file": path, "before": old_size, "after": new_size, "poster": poster_query(path)}
                  for path, (old_size, new_size) in videos]
        recent_music = [{"name": os.path.basename(path), "file": path, "before": old_size, "after": new_size}
                        for path, (old_size, new_size) in songs]
        return {"done": len(done), "skipped": len(skipped), "total": total,
                "before": sum(old_size for old_size, _ in done.values()), "after": sum(new_size for _, new_size in done.values()),
                "recent": recent, "recent_music": recent_music}

    @staticmethod
    def log_tail(lines=40):
        try:
            with open(core.LOG, "rb") as f:
                f.seek(0, 2)
                f.seek(max(0, f.tell() - 16000))
                return f.read().decode(errors="replace").splitlines()[-lines:]
        except OSError:
            return []

    def status(self):
        """Shared by every open browser tab; rebuilt at most every 2 seconds."""
        with self.status_lock:
            if time.time() - self.status_cache["at"] > 2:
                cfg = core.load_config()
                self.status_cache = {"at": time.time(), "data": {
                    "workers": [self.worker(worker) for worker in worker_map()], "queue": [dict(item, poster="" if core.MUSIC_EXT.search(item["file"]) else poster_query(item["file"]))
                              for item in core.queue_items()],   # songs have no movie poster (1.47.0: 3,600 songs took 7 s)
                    "summary": self.summary(), "system": STATS.snapshot(), "log": self.log_tail(),
                    "backlog_count": len(self.backlog()), "rescan": self.rescan,
                    "backlog_order": cfg["queue"]["backlog_order"], "now": time.time(), "version": core.VERSION}}
                data = self.status_cache["data"]
                data["setup"] = setup_steps(cfg, data)
                data["trial"] = (core.trial() or {}).get("state")      # "Try it first": running, held or None (1.66.0)
                with core.db() as con:
                    rescan_summary = json.loads(core.meta_get(con, "last_full_rescan_summary") or "null") or {}
                data["cleanup"] = {"deleted": rescan_summary.get("deleted", []), "replaced": rescan_summary.get("replaced", 0),
                                "moved": rescan_summary.get("moved", 0),
                                "held": rescan_summary.get("cleanup_held", ""), "offline": rescan_summary.get("offline_folders", []),
                                "at": rescan_summary.get("started")}
                for worker in data["workers"]:
                    gpu = worker_gpu(worker["name"], data["system"]["gpus"], cfg)
                    if gpu:
                        gpu["worker"] = worker["name"]
            return self.status_cache["data"]

    def invalidate(self):
        self.status_cache["at"] = 0

    # ---- actions ----
    @staticmethod
    def run_mediaenc(*args):
        result = subprocess.run([MEDIAENC, *args], capture_output=True, text=True, timeout=1900)
        return (result.stdout + result.stderr).strip()

    def add(self, path):
        path = os.path.realpath(path)
        if not core.in_watch_folders(path) or not core.VIDEO_EXT.search(path) or not os.path.isfile(path):
            raise ValueError("Only video files inside a watch folder can be queued.")
        with core.db() as con:
            if not core.add_to_queue(con, path, "you"):
                raise ValueError("Already in the queue.")
        self.backlog_cache["at"] = 0
        self.invalidate()
        return f"Queued: {os.path.basename(path)}. The next free GPU takes it after its current file."

    def control(self, worker, action):
        if worker not in worker_map():
            raise ValueError("Unknown worker.")
        args = {"start": ["start", worker], "stop": ["stop", worker], "stop-after": ["stop", "--after", worker],
                "pause": ["pause", worker], "resume": ["resume", worker]}
        self.invalidate()
        if action == "cancel-stop-after":
            core.audit("worker cancel-stop-after", worker)
            (STATE / worker / "stop-after").unlink(missing_ok=True)
            return f"[{worker}] will keep going after the current file."
        if action not in args:
            raise ValueError("Unknown action.")
        core.audit(f"worker {action}", worker)
        return self.run_mediaenc(*args[action])

    def start_full_rescan(self):
        if self.rescan.get("running"):
            raise ValueError("A full rescan is already running.")
        self.rescan = {"running": True, "files": 0, "total": None, "started": time.time()}

        def work():
            try:
                result = core.full_rescan(lambda s: self.rescan.update(s, running=True))
                self.rescan = dict(result, running=False)
            except Exception as e:
                self.rescan = {"running": False, "error": f"{type(e).__name__}: {e}"}
            self.backlog_cache["at"] = 0
            self.invalidate()
        threading.Thread(target=work, daemon=True).start()
        return "Full rescan started. Progress shows on the Settings page."


ENCODER = Encoder()


def view_mode():
    """"simple" or "advanced": how the dashboard opens (features/simple.py), asked before its features load."""
    return (core.load_config().get("simple") or {}).get("view", "advanced")


def new_install_defaults():
    """The first account was just made. On a brand-new install, features may set friendlier defaults (hook
    "new_install"). An install that already has folders or encodes keeps its settings as they are."""
    cfg = core.load_config()
    if core.watch_folders(cfg, ("movies", "tv", "music")) or cfg["setup"]["wizard_done"] or core.read_done():
        return
    features.run_hook("new_install", cfg)
    core.save_config(cfg)


def setup_steps(cfg, d):
    """First-run checklist shown on the dashboard until everything needed is done."""
    temp_free = 0
    try:
        disk = os.statvfs(cfg["paths"]["temp"])
        temp_free = disk.f_bavail * disk.f_frsize
    except OSError:
        pass
    ever = d["summary"]["done"] > 0 or any(worker["state"] != "stopped" for worker in d["workers"])
    return [
        {"step": "Add your movie and TV folders", "done": bool(core.watch_folders(cfg)), "where": "Watch folders"},
        {"step": "Tick at least one GPU", "done": bool(d["workers"]), "where": "Machines & GPUs"},
        {"step": "Temp encode folder with 60 GB free", "done": temp_free >= 60e9, "where": "General"},
        {"step": "Run a full rescan to build the backlog", "done": d["summary"]["total"] > 0, "where": "Scanning"},
        {"step": "Press Start on a GPU", "done": ever, "where": "Machines & GPUs"},
    ]


def platform_name():
    try:
        info = dict(line.split("=", 1) for line in Path("/etc/os-release").read_text().splitlines() if "=" in line)
        return {"name": info.get("PRETTY_NAME", "").strip('"'), "id": info.get("ID", ""), "like": info.get("ID_LIKE", "")}
    except OSError:
        return {"name": "", "id": "", "like": ""}


def worker_gpu(name, gpus, cfg=None):
    """The GPU a worker encodes on, from the stats list (by UUID; no UUID = the machine's first GPU)."""
    cfg = cfg or core.load_config()
    worker = core.workers(cfg).get(name)
    if not worker or worker.get("cpu"):
        return None                        # the CPU-only music worker has no GPU (no temperature, no GPU watts)
    mine = [gpu for gpu in gpus if gpu.get("machine") == worker["machine"]]
    if worker.get("gpu_uuid"):
        return next((gpu for gpu in mine if gpu["uuid"] == worker["gpu_uuid"]), None)
    return mine[0] if mine else None


def power_sampler(every=15):
    """Every 15 s: log the power draw of each GPU that is encoding, priced by time of day."""
    last = time.time()
    while True:
        time.sleep(every)
        now = time.time()
        seconds, last = min(now - last, every * 4), now
        try:
            cfg = core.load_config()
            gpus = None
            for name in worker_map():
                worker = ENCODER.worker(name)
                if worker["state"] not in ("running", "idle") or not worker["current"] or \
                        worker["current"].get("phase") in ("upload", "download"):
                    continue
                if gpus is None:
                    gpus = STATS.local_gpus() + STATS.remote_gpus()
                gpu = worker_gpu(name, gpus)
                if gpu and gpu["power"]:
                    watts = gpu["power"] + cfg["power"]["extra_watts"].get(name, 50)
                    power.record(name, worker["current"]["file"], watts, seconds, cfg)
        except Exception as e:
            print("power sampler:", e, flush=True)


# ------------------------------------------------------------- settings ---
def public_settings():
    cfg = core.load_config()
    for section, key in (*SECRET_FIELDS, *features.secret_fields()):   # never send secrets back to the browser
        cfg[section][key + "_set"] = bool(cfg[section].get(key))
        cfg[section][key] = ""
    # API tokens (features/api_access.py): the browser gets only a count; the list comes from
    # /api/api-tokens without the secret (the hand-typed token of before 1.48.0 included). (1.48.0)
    if isinstance(cfg.get("api_access"), dict):
        cfg["api_access"] = {"tokens": len(cfg["api_access"].get("tokens") or []) + bool(cfg["api_access"].get("token"))}
    for app in ("radarr", "sonarr"):
        cfg["arr"][app]["api_key_set"] = bool(cfg["arr"][app]["api_key"])
        cfg["arr"][app]["api_key"] = ""
    crowdsec = cfg["security"]["crowdsec"]
    crowdsec["api_key_set"], crowdsec["api_key"] = bool(crowdsec["api_key"]), ""
    account = ACCOUNTS.data()
    cfg["account"] = {"username": ACCOUNTS.username(), "twofa": bool(account.get("totp_secret")),
                      "recovery_left": len(account.get("recovery", []))}
    cfg["security_logs"] = {"access": str(security.ACCESS_LOG), "auth": str(security.AUTH_LOG), "app": str(APP), "data": str(core.DATA)}
    cfg["version"] = core.VERSION
    with core.db() as con:
        cfg["status"] = {"last_scan": core.meta_get(con, "last_scan"),
                         "last_full_rescan": core.meta_get(con, "last_full_rescan"),
                         "last_full_rescan_summary": json.loads(core.meta_get(con, "last_full_rescan_summary") or "null"),
                         "mail_last_sent": core.meta_get(con, "mail_last_sent"),
                         "mail_last_error": core.meta_get(con, "mail_last_error")}
    cfg["ai"]["local"] = ai.is_local(cfg["ai"]["url"]) if cfg["ai"]["url"] else True
    done = core.read_done()
    before, after = sum(old_size for old_size, _ in done.values()), sum(new_size for _, new_size in done.values())
    cfg["encode_presets"] = core.ENCODE_PRESETS
    cfg["audio_codecs"] = core.AUDIO_CODECS                  # the menus of Audio → Custom (1.45.0)
    cfg["extra_stereo_codecs"] = list(core.EXTRA_STEREO_CODECS)
    # how much each kind has been made smaller, for the Movies and TV pages of Settings → Encoding
    by_kind = {}
    for path, (old_size, new_size) in done.items():
        kind = core.kind_of(path, cfg) or "movies"
        totals = by_kind.setdefault(kind, [0, 0, 0])
        totals[0] += 1; totals[1] += old_size; totals[2] += new_size
    cfg["encode_stats_by_kind"] = {kind: {"files": files, "saving": round(100 * (1 - new / old)) if old else None}
                                   for kind, (files, old, new) in by_kind.items()}
    cfg["encode_stats"] = {"files": len(done), "saving": round(100 * (1 - after / before)) if before else None}
    cfg["ai_presets"] = {name: {"url": url, "key": needs_key, "local": local, "link": link, "paid": paid}
                         for name, (url, needs_key, local, link, paid) in ai.PRESETS.items()}
    cfg["status"]["hourly_timer"] = systemctl("is-enabled", "media-encode-scan.timer") == "enabled"
    return cfg


def whole_number(value, lowest, highest, plain_name):
    """A posted setting as a whole number between lowest and highest, or a clear error message."""
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        raise ValueError(f"{plain_name} must be a whole number.")
    if not lowest <= number <= highest:
        raise ValueError(f"{plain_name} must be between {lowest} and {highest}.")
    return number


# ------------------------------------------------------ folder browser ---
DRIVE_TYPES = ("ext4", "ext3", "xfs", "btrfs", "zfs", "ntfs", "ntfs3", "fuseblk", "exfat", "vfat", "nfs", "nfs4", "cifs", "smb3", "f2fs")


def drives():
    """Mounted drives worth offering as shortcuts (real disks and network shares, not system mounts)."""
    found = []
    try:
        for line in open("/proc/mounts"):
            device, mount_point, fs_type = line.split()[:3]
            mount_point = mount_point.replace("\\040", " ")
            if fs_type in DRIVE_TYPES and not mount_point.startswith(("/boot", "/snap", "/var/", "/run/", "/sys", "/proc")):
                found.append(mount_point)
    except OSError:
        pass
    return sorted(set(found))


def browse_folders(typed_path):
    """One folder's subfolders, for the Browse… window. Only folder names are listed, never files.
    A path that doesn't exist (yet) starts from the nearest folder above it that does."""
    folder = os.path.realpath(os.path.expanduser((typed_path or "").strip() or "~"))
    while not os.path.isdir(folder) and folder != "/":
        folder = os.path.dirname(folder)
    subfolders = []
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if not entry.name.startswith(".") and entry.is_dir(follow_symlinks=True):
                    subfolders.append(entry.name)
    except OSError as e:
        raise ValueError(f"Can't open {folder}: {e.strerror}")
    shortcuts = [("Home", os.path.expanduser("~")), ("Whole PC", "/")] + [(mount, mount) for mount in drives() if mount != "/"]
    return {"path": folder, "parent": os.path.dirname(folder) if folder != "/" else "",
            "folders": sorted(subfolders, key=str.lower)[:2000], "writable": os.access(folder, os.W_OK),
            "shortcuts": [{"name": name, "path": path} for name, path in shortcuts]}


def make_folder(parent, name):
    """New folder… in the Browse window. A plain name only: no slashes, no "..", nothing hidden."""
    name = (name or "").strip()
    if not name or "/" in name or name in (".", "..") or name.startswith("."):
        raise ValueError("Type a folder name without slashes, e.g. macenc-temp.")
    target = os.path.join(os.path.realpath(parent), name)
    try:
        os.makedirs(target, exist_ok=False)
    except FileExistsError:
        raise ValueError("A folder with that name is already there.")
    except OSError as e:
        raise ValueError(f"Can't make the folder: {e.strerror}")
    return target


RUNNING_PORT = None   # the port this dashboard is listening on (set at start-up)


def port_is_free(port):
    """True if nothing else on this PC is listening on that port."""
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("0.0.0.0", port))
            return True
        except OSError:
            return False


def running_as_service():
    """True if this process is the main process of the systemd user service macenc-web."""
    try:
        output = subprocess.run(["systemctl", "--user", "show", "-p", "MainPID", "--value", "macenc-web"],
                                capture_output=True, text=True, timeout=5).stdout.strip()
        return output == str(os.getpid())
    except (OSError, subprocess.SubprocessError):
        return False


def change_port(typed_port):
    """Settings → General → Dashboard port: save the new port, then restart the dashboard on it.
    Returns {"message", "port", "restarting"}."""
    try:
        new_port = int(str(typed_port).strip())
    except ValueError:
        raise ValueError("The port must be a whole number, e.g. 8095.")
    if not 1024 <= new_port <= 65535:
        raise ValueError("Pick a port from 1024 to 65535 (lower ones need root).")
    cfg = core.load_config()
    current_port = RUNNING_PORT or cfg["web"]["port"]
    if new_port == current_port:
        return {"message": f"macenc already uses port {new_port}.", "port": new_port, "restarting": False}
    if not port_is_free(new_port):
        raise ValueError(f"Port {new_port} is already used by another program on this PC. Pick another one.")
    if os.environ.get("MACENC_WEB_PORT"):
        raise ValueError("The port is fixed by MACENC_WEB_PORT in the service file; change it there.")
    cfg["web"]["port"] = new_port
    core.save_config(cfg)
    # Restart only if this process really is the macenc-web service; a test copy just saves.
    if not running_as_service():
        return {"message": f"Saved port {new_port}. Restart macenc to use it.", "port": new_port, "restarting": False}

    def restart_soon():
        time.sleep(1.5)          # let this answer reach the browser first
        subprocess.Popen(["systemctl", "--user", "--no-block", "restart", "macenc-web"])  # --no-block: systemd finishes it after we exit
    threading.Thread(target=restart_soon, daemon=True).start()
    return {"message": f"Moving macenc to port {new_port}…", "port": new_port, "restarting": True}


def toggle_requirement(setting, turn_on):
    """An on/off switch on the Requirements page: each comes from a feature (features/<name>.py, toggle=)."""
    message = features.toggle(setting, turn_on)
    ENCODER.invalidate()
    return message


def apply_encode_settings(posted_encode, target):
    """Settings → Encoding → Video, checked and written into `target`: the Movies settings
    (cfg["encode"]) or TV's own (cfg["tv"]["encode"], 1.45.0)."""
    preset = posted_encode.get("preset")
    if preset not in list(core.ENCODE_PRESETS) + ["custom"]:
        raise ValueError("Unknown encoding preset.")
    target["preset"] = preset
    custom_values = posted_encode.get("custom") or {}
    limits = {"cq_4k": (15, 40), "cq_1080p": (15, 40), "cq_720p": (15, 40), "max_4k_sdr": (2, 80),
              "max_4k_hdr": (2, 80), "max_1080p": (1, 40), "max_720p": (0.5, 20)}
    for k, (lowest, highest) in limits.items():
        if k in custom_values:
            try:
                v = float(custom_values[k])
            except (TypeError, ValueError):
                raise ValueError("Quality values must be numbers.")
            if not lowest <= v <= highest:
                raise ValueError(f"{k.replace('_', ' ')} must be between {lowest} and {highest}.")
            target["custom"][k] = int(v) if k.startswith("cq") else v
    try:
        ratio, saving = float(posted_encode.get("skip_ratio", 1.4)), int(posted_encode.get("min_saving", 15))
    except (TypeError, ValueError):
        raise ValueError("Skip threshold and minimum saving must be numbers.")
    if not (1.0 <= ratio <= 4 and 0 <= saving <= 80):
        raise ValueError("Skip threshold: 1.0–4.0. Minimum saving: 0–80%.")
    target.update(skip_ratio=ratio, min_saving=saving)
    if "av1" in posted_encode:
        target["av1"] = bool(posted_encode["av1"])
    for switch in ("animation", "audio_only"):
        if switch in posted_encode:
            target[switch] = bool(posted_encode[switch])
    if "audio_only_min_saving" in posted_encode:
        target["audio_only_min_saving"] = whole_number(posted_encode["audio_only_min_saving"], 1, 50,
                                                              "Audio-only: minimum saving")


def language_codes(value):
    """"eng, spa" or a list -> ["eng", "spa"], checked; raises ValueError in plain English."""
    codes = []
    for code in (value if isinstance(value, list) else str(value or "").split(",")):
        code = core.lang_code(str(code))
        if code and not re.match(r"^[a-z]{2,3}$", code):
            raise ValueError(f"Language codes look like eng, spa, jpn (not '{code}').")
        if code and code not in codes:
            codes.append(code)
    return codes


def apply_audio_settings(posted_audio, target):
    """Settings → Encoding → Audio, checked and written into `target` (Movies or TV's own)."""
    if posted_audio.get("original") not in ("asian", "always", "never") or posted_audio.get("lossless") not in ("convert", "small", "keep", "custom"):
        raise ValueError("Unknown audio option.")
    target.update(languages=language_codes(posted_audio.get("languages")), original=posted_audio["original"],
                  lossless=posted_audio["lossless"], commentary=bool(posted_audio.get("commentary")),
                  add_stereo=bool(posted_audio.get("add_stereo")))
    # Custom (1.45.0): a format and bitrate for each channel layout, from the menus
    layouts = {"stereo": "stereo tracks", "surround51": "5.1 tracks", "surround71": "7.1 tracks"}
    posted_custom = posted_audio.get("custom") or {}
    custom = copy.deepcopy(target.get("custom") or core.DEFAULTS["audio"]["custom"])
    for layout, plain_name in layouts.items():
        if layout not in posted_custom:
            continue
        codec = (posted_custom[layout] or {}).get("codec")
        bitrate = (posted_custom[layout] or {}).get("bitrate") or ""
        if codec not in core.AUDIO_CODECS:
            raise ValueError(f"Audio → Custom: pick a format for {plain_name}.")
        choices = core.AUDIO_CODECS[codec]["bitrates"]
        if choices and bitrate not in choices:
            raise ValueError(f"Audio → Custom: {core.AUDIO_CODECS[codec]['label']} for {plain_name} can be "
                             f"{choices[0]} to {choices[-1]}.")
        custom[layout] = {"codec": codec, "bitrate": bitrate if choices else ""}
    target["custom"] = custom
    if "extra_stereo" in posted_audio:
        codec = (posted_audio["extra_stereo"] or {}).get("codec")
        bitrate = (posted_audio["extra_stereo"] or {}).get("bitrate")
        if codec not in core.EXTRA_STEREO_CODECS or bitrate not in core.AUDIO_CODECS[codec]["bitrates"]:
            raise ValueError("Audio: pick a format and bitrate for the extra stereo track.")
        target["extra_stereo"] = {"codec": codec, "bitrate": bitrate}


def apply_subtitle_settings(posted_subtitles, target):
    """Settings → Encoding → Subtitles, checked and written into `target` (Movies or TV's own)."""
    target.update(languages=language_codes(posted_subtitles.get("languages")), unknown=bool(posted_subtitles.get("unknown")),
                  forced_only=bool(posted_subtitles.get("forced_only")), sdh=bool(posted_subtitles.get("sdh")),
                  image=bool(posted_subtitles.get("image")))


def apply_tv_settings(posted_tv, cfg):
    """Settings → Encoding → TV (1.45.0): the "Use the Movies settings" switch, and TV's own video,
    audio and subtitle settings. When TV gets its own settings for the first time, they start as a
    copy of the Movies settings, so nothing changes until you change something."""
    tv = cfg.setdefault("tv", copy.deepcopy(core.DEFAULTS["tv"]))
    if "same_as_movies" in posted_tv:
        turning_off = tv.get("same_as_movies", True) and not posted_tv["same_as_movies"]
        tv["same_as_movies"] = bool(posted_tv["same_as_movies"])
        if turning_off:
            for section in core.PER_KIND_SECTIONS:
                if section not in posted_tv:
                    tv[section] = copy.deepcopy(cfg[section])
    for section, apply in (("encode", apply_encode_settings), ("audio", apply_audio_settings),
                           ("subtitles", apply_subtitle_settings)):
        if section in posted_tv:
            tv[section] = copy.deepcopy(tv.get(section) or cfg[section])
            apply(posted_tv[section], tv[section])


def update_settings(new):
    cfg = core.load_config()
    if "watch_folders" in new:
        new_watch_folders = {}
        for kind in ("movies", "tv", "music"):     # music folders came with the Music feature (1.43.0)
            folders = []
            for typed_folder in (new["watch_folders"].get(kind) or []):
                typed_folder = (typed_folder or "").strip().rstrip("/")
                if not typed_folder:
                    continue
                if not typed_folder.startswith("/") or not os.path.isdir(typed_folder):
                    raise ValueError(f"Folder not found: {typed_folder}")
                real_folder = os.path.realpath(typed_folder)     # follow symlinks before checking
                if real_folder in (str(APP), str(core.DATA), "/") or real_folder.startswith((str(APP) + "/", str(core.DATA) + "/")):
                    raise ValueError(f"Not allowed as a watch folder: {typed_folder}")
                if real_folder not in folders:
                    folders.append(real_folder)
            new_watch_folders[kind] = folders
        if not new_watch_folders["movies"] and not new_watch_folders["tv"]:
            raise ValueError("Keep at least one watch folder.")
        if "music" not in new["watch_folders"]:
            new_watch_folders["music"] = cfg["watch_folders"].get("music", [])   # not sent: leave the music folders alone
        cfg["watch_folders"] = new_watch_folders
    if "queue" in new:
        order = new["queue"].get("backlog_order", cfg["queue"]["backlog_order"])
        if order not in core.BACKLOG_ORDERS:
            raise ValueError("Unknown backlog order.")
        cfg["queue"]["backlog_order"] = order
    if "scan" in new:
        hourly = bool(new["scan"].get("hourly"))
        cfg["scan"]["hourly"] = hourly
        systemctl("enable" if hourly else "disable", "--now", "media-encode-scan.timer")
    if "plex" in new:
        posted_plex = new["plex"]
        url = (posted_plex.get("url") or "").strip().rstrip("/")
        if url and not re.match(r"^https?://", url):
            raise ValueError("Plex address must start with http:// or https://")
        cfg["plex"].update(enabled=bool(posted_plex.get("enabled")), url=url or cfg["plex"]["url"])
        for switch in ("markers", "give_way"):
            if switch in posted_plex:
                cfg["plex"][switch] = bool(posted_plex[switch])
        if posted_plex.get("token"):
            cfg["plex"]["token"] = posted_plex["token"].strip()
        if posted_plex.get("token_clear"):
            cfg["plex"]["token"] = ""
    if "mail" in new:
        posted_mail = new["mail"]
        send_time = (posted_mail.get("time") or "08:00").strip()
        if not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", send_time):
            raise ValueError("Email time must look like 08:00.")
        if posted_mail.get("security") not in ("starttls", "ssl", "none"):
            raise ValueError("Unknown email security setting.")
        try:
            port = int(posted_mail.get("port") or 0)
        except ValueError:
            raise ValueError("Email port must be a number.")
        for field in ("to", "from"):
            if posted_mail.get(field) and not re.match(r"^[^@\s,]+@[^@\s,]+\.[^@\s,]+$", posted_mail[field].strip()):
                raise ValueError(f"Email '{field}' address doesn't look right.")
        cfg["mail"].update(enabled=bool(posted_mail.get("enabled")), host=(posted_mail.get("host") or "").strip(), port=port,
                           security=posted_mail["security"], username=(posted_mail.get("username") or "").strip(),
                           **{"from": (posted_mail.get("from") or "").strip()}, to=(posted_mail.get("to") or "").strip(), time=send_time)
        if posted_mail.get("password"):
            cfg["mail"]["password"] = posted_mail["password"]
        if posted_mail.get("password_clear"):
            cfg["mail"]["password"] = ""
        if cfg["mail"]["enabled"] and not (cfg["mail"]["host"] and cfg["mail"]["to"]):
            raise ValueError("To turn on the daily email, fill in the mail server and the 'send to' address.")
    if "paths" in new:
        temp_folder = os.path.realpath((new["paths"].get("temp") or "").strip() or str(core.DATA / "tmp"))
        if not os.path.isdir(temp_folder):
            raise ValueError(f"Folder not found: {temp_folder}")
        if not os.access(temp_folder, os.W_OK):
            raise ValueError(f"macenc can't write to {temp_folder}.")
        if temp_folder == "/" or core.in_watch_folders(temp_folder + "/x", cfg) or temp_folder in core.watch_folders(cfg):
            raise ValueError("Pick a folder outside the movie/TV folders (Plex would see half-finished files).")
        disk = os.statvfs(temp_folder)
        if disk.f_bavail * disk.f_frsize < 60e9:
            raise ValueError("That drive has less than 60 GB free: a 4K encode needs up to ~30 GB per GPU.")
        cfg["paths"]["temp"] = temp_folder
    if "ai" in new:
        posted_ai = new["ai"]
        for k in ("url", "searxng"):
            v = (posted_ai.get(k) or "").strip().rstrip("/")
            if v and not re.match(r"^https?://", v):
                raise ValueError("AI and SearXNG addresses must start with http:// or https://")
            cfg["ai"][k] = v
        key_file = (posted_ai.get("key_file") or "").strip()
        if key_file and not os.path.isfile(key_file):
            raise ValueError(f"API key file not found: {key_file}")
        cfg["ai"].update(enabled=bool(posted_ai.get("enabled")), model=(posted_ai.get("model") or "").strip(), key_file=key_file,
                         no_thinking=bool(posted_ai.get("no_thinking", True)))
        if posted_ai.get("api_key"):
            cfg["ai"]["api_key"] = posted_ai["api_key"].strip()
        if posted_ai.get("api_key_clear"):
            cfg["ai"]["api_key"] = ""
        if cfg["ai"]["enabled"] and not (cfg["ai"]["url"] and cfg["ai"]["model"]):
            raise ValueError("To turn on the AI helper, fill in its address and model name.")
    if "security" in new:
        posted_security = new["security"]
        nets = []
        for network in (posted_security.get("trusted_proxies") if isinstance(posted_security.get("trusted_proxies"), list)
                  else str(posted_security.get("trusted_proxies") or "").replace(",", " ").split()):
            try:
                nets.append(str(ipaddress.ip_network(network.strip(), strict=False)))
            except ValueError:
                raise ValueError(f"Not an address or network: {network} (examples: 127.0.0.1/32, 172.16.0.0/12)")
        try:
            after = int(posted_security.get("captcha_after", 2))
        except (TypeError, ValueError):
            raise ValueError("Captcha: a number of failed logins.")
        if not 0 <= after <= 20:
            raise ValueError("Captcha after 0–20 failed logins (0 = always).")
        cfg["security"].update(trusted_proxies=nets, captcha_after=after, access_log=bool(posted_security.get("access_log", True)))
        posted_crowdsec = posted_security.get("crowdsec") or {}
        url = (posted_crowdsec.get("url") or "").strip().rstrip("/")
        if url and not re.match(r"^https?://", url):
            raise ValueError("CrowdSec address must start with http://")
        cfg["security"]["crowdsec"].update(enabled=bool(posted_crowdsec.get("enabled")), url=url or "http://127.0.0.1:8080")
        if posted_crowdsec.get("api_key"):
            cfg["security"]["crowdsec"]["api_key"] = posted_crowdsec["api_key"].strip()
        if cfg["security"]["crowdsec"]["enabled"] and not cfg["security"]["crowdsec"]["api_key"]:
            raise ValueError("Paste the CrowdSec bouncer key first (cscli bouncers add macenc).")
    if "arr" in new:
        posted_arr = new["arr"]
        config_dir = (posted_arr.get("config_dir") or "").strip().rstrip("/")
        if config_dir and not os.path.isdir(config_dir):
            raise ValueError(f"Folder not found: {config_dir}")
        cfg["arr"]["config_dir"] = config_dir
        if "stop_upgrades" in posted_arr:
            cfg["arr"]["stop_upgrades"] = bool(posted_arr["stop_upgrades"])
        for switch in ("tag_encoded", "wait_for_season"):
            if switch in posted_arr:
                cfg["arr"][switch] = bool(posted_arr[switch])
        if "tag" in posted_arr:
            tag = (posted_arr.get("tag") or "").strip().lower()
            if not re.match(r"^[a-z0-9][a-z0-9-]{0,40}$", tag):
                raise ValueError("Tag: lowercase letters, numbers and dashes (like macenc-encoded).")
            cfg["arr"]["tag"] = tag
        if "season_wait_hours" in posted_arr:
            cfg["arr"]["season_wait_hours"] = whole_number(posted_arr["season_wait_hours"], 1, 168, "Season wait (hours)")
        if "give_up_days" in posted_arr:
            try:
                give_up_days = int(posted_arr["give_up_days"])
            except (TypeError, ValueError):
                raise ValueError("Days before giving up on a 7.1 copy must be a whole number.")
            if not 1 <= give_up_days <= 3650:
                raise ValueError("Days before giving up on a 7.1 copy must be between 1 and 3650.")
            cfg["arr"]["give_up_days"] = give_up_days
        for app in ("radarr", "sonarr"):
            posted_app = posted_arr.get(app) or {}
            url = (posted_app.get("url") or "").strip().rstrip("/")
            if url and not re.match(r"^https?://", url):
                raise ValueError(f"{app.title()} address must start with http://")
            cfg["arr"][app]["url"] = url
            if posted_app.get("api_key"):
                cfg["arr"][app]["api_key"] = posted_app["api_key"].strip()
    if "popularity" in new:
        posted_popularity = new["popularity"]
        numbers = {  # setting: (plain name, lowest, highest, whole number?)
            "min_votes": ("IMDb votes for 4K", 1000, 10_000_000, True),
            "new_days": ("days a film counts as new", 1, 3650, True),
            "new_min_popularity": ("TMDb popularity for new films", 0, 100_000, False),
            "min_rating": ("lowest IMDb rating", 0, 10, False),
            "min_rotten_tomatoes": ("lowest Rotten Tomatoes %", 0, 100, True),
            "sonarr_min_votes": ("votes for 4K shows", 1000, 10_000_000, True),
        }
        for setting, (plain_name, lowest, highest, whole) in numbers.items():
            try:
                value = float(posted_popularity.get(setting))
            except (TypeError, ValueError):
                raise ValueError(f"Popularity: {plain_name} must be a number.")
            if not lowest <= value <= highest:
                raise ValueError(f"Popularity: {plain_name} must be between {lowest:,} and {highest:,}.")
            cfg["popularity"][setting] = int(value) if whole else value
        for setting in ("radarr_4k_profile", "radarr_1080p_profile", "sonarr_4k_profile", "sonarr_1080p_profile"):
            cfg["popularity"][setting] = (posted_popularity.get(setting) or "").strip()
        cfg["popularity"]["enabled"] = bool(posted_popularity.get("enabled"))
        cfg["popularity"]["sonarr"] = bool(posted_popularity.get("sonarr"))
        if cfg["popularity"]["enabled"] and not (cfg["popularity"]["radarr_4k_profile"] and cfg["popularity"]["radarr_1080p_profile"]):
            raise ValueError("Popularity: type the names of the Radarr 4K and 1080p profiles first.")
        if cfg["popularity"]["sonarr"] and not (cfg["popularity"]["sonarr_4k_profile"] and cfg["popularity"]["sonarr_1080p_profile"]):
            raise ValueError("Popularity: type the names of the Sonarr 4K and 1080p profiles first.")
    if "encode" in new:
        apply_encode_settings(new["encode"], cfg["encode"])
    if "heat" in new:
        posted_heat = new["heat"]
        pause_at = whole_number(posted_heat.get("pause_at"), 60, 95, "Pause at")
        resume_at = whole_number(posted_heat.get("resume_at"), 40, 90, "Resume at")
        if resume_at >= pause_at:
            raise ValueError("GPU temperature: 'resume at' must be lower than 'pause at'.")
        cfg["heat"].update(enabled=bool(posted_heat.get("enabled")), pause_at=pause_at, resume_at=resume_at)
    if "quality_check" in new:
        posted_check = new["quality_check"]
        if posted_check.get("on_low") not in ("flag", "keep_original"):
            raise ValueError("Quality check: unknown choice for a low score.")
        try:
            min_ssim, min_vmaf = float(posted_check.get("min_ssim")), float(posted_check.get("min_vmaf"))
        except (TypeError, ValueError):
            raise ValueError("Quality check: the minimum scores must be numbers.")
        if not (0.8 <= min_ssim <= 1 and 50 <= min_vmaf <= 100):
            raise ValueError("Quality check: SSIM minimum 0.80–1.00, VMAF minimum 50–100.")
        cfg["quality_check"].update(enabled=bool(posted_check.get("enabled")), on_low=posted_check["on_low"],
                                    min_ssim=min_ssim, min_vmaf=min_vmaf,
                                    seconds=whole_number(posted_check.get("seconds"), 10, 120, "Quality check: sample length"))
    if "backup" in new:
        posted_backup = new["backup"]
        folder = os.path.realpath((posted_backup.get("folder") or "").strip() or "/")
        if not os.path.isdir(os.path.dirname(folder)) or folder == "/":
            raise ValueError(f"Backup folder: {folder} isn't inside a folder that exists.")
        inside_macenc = folder in (str(APP), str(core.DATA)) or folder.startswith((str(APP) + "/", str(core.DATA) + "/"))
        if inside_macenc and folder != str(core.DATA / "backups"):      # the default "backups" folder is the one exception
            raise ValueError("Backup folder: pick a folder outside macenc (ideally on another drive).")
        backup_time = (posted_backup.get("time") or "03:30").strip()
        if not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", backup_time):
            raise ValueError("Backup time must look like 03:30.")
        cfg["backup"].update(enabled=bool(posted_backup.get("enabled")), folder=folder, time=backup_time,
                             keep=whole_number(posted_backup.get("keep"), 1, 365, "Backups to keep"))
    features.save_settings(cfg, new)          # sections of features/ (Bazarr…), checked by their field types
    if "audio" in new:
        apply_audio_settings(new["audio"], cfg["audio"])
    if "subtitles" in new:
        apply_subtitle_settings(new["subtitles"], cfg["subtitles"])
    if "tv" in new:
        apply_tv_settings(new["tv"], cfg)
    if "library" in new:
        posted_library = new["library"]
        if posted_library.get("thumb_size") not in library.THUMB_WIDTHS or int(posted_library.get("per_page", 0)) not in (25, 50, 100):
            raise ValueError("Thumbnail size: small/medium/large. Movies per page: 25, 50 or 100.")
        cfg["library"].update(thumbnails=bool(posted_library.get("thumbnails")), thumb_size=posted_library["thumb_size"],
                              per_page=int(posted_library["per_page"]))
    if "about" in new:
        cfg["about"]["owner"] = str(new["about"].get("owner") or "").strip()[:80]
    reprice = False
    if "power" in new:
        posted_power = new["power"]
        location = posted_power.get("location") or {}
        cfg["power"]["location"] = {k: str(location.get(k) or "").strip()[:80]
                                    for k in ("country", "state", "county", "city", "utility", "plan")}
        cfg["power"]["currency"] = (str(posted_power.get("currency") or "$").strip() or "$")[:4]
        if "rates" in posted_power:
            rates = power.validate_rates(posted_power["rates"])
            reprice = rates != cfg["power"]["rates"]
            cfg["power"]["rates"] = rates
        for k, v in (posted_power.get("extra_watts") or {}).items():
            if k in worker_map():
                try:
                    cfg["power"]["extra_watts"][k] = max(0, min(1000, int(v)))
                except (TypeError, ValueError):
                    raise ValueError("Extra watts must be a whole number.")
    core.save_config(cfg)
    core.audit("settings saved", ", ".join(sorted(new.keys())))   # section names only, never values
    if reprice:
        threading.Thread(target=power.reprice, daemon=True).start()
    ENCODER.backlog_cache["at"] = 0
    ENCODER.invalidate()
    return "Settings saved."


# ------------------------------------------------------ machines & gpus ---
SLUG = re.compile(r"[^a-z0-9]+")


def machines_info():
    cfg = core.load_config()
    public_key_file = core.APP_KEY.with_suffix(".pub")
    all_workers = core.workers(cfg)
    return {
        "machines": [dict(machine, id=k, workers=[worker_id for worker_id, v in all_workers.items() if v["machine"] == k])
                     for k, machine in core.machines(cfg).items()],
        "workers": [{"id": k, "label": core.worker_label(k, cfg), "machine": v["machine"], "gpu_uuid": v.get("gpu_uuid", ""),
                     "cpu": bool(v.get("cpu")),
                     "unit": v["unit"], "autostart": systemctl("is-enabled", v["unit"]) == "enabled",
                     "extra_watts": cfg["power"]["extra_watts"].get(k, 50)} for k, v in all_workers.items()],
        "app_key": str(core.APP_KEY), "app_pubkey": public_key_file.read_text().strip() if public_key_file.exists() else "",
        "this_user": os.environ.get("USER", ""), "this_host": os.uname().nodename,
    }


def machine_from(data, existing=None):
    machine = dict(existing or {}, type="ssh")
    machine["name"] = (data.get("name") or "").strip()[:40]
    machine["host"] = (data.get("host") or "").strip()
    machine["user"] = (data.get("user") or "").strip()
    machine["tmp"] = (data.get("tmp") or "").strip().rstrip("/")
    machine["key"] = (data.get("key") or "").strip() or str(core.APP_KEY)
    try:
        machine["port"] = int(data.get("port") or 22)
    except ValueError:
        raise ValueError("Port must be a number.")
    if not machine["name"]:
        raise ValueError("Give the machine a name.")
    if not re.match(r"^[A-Za-z0-9.-]+$", machine["host"]):
        raise ValueError("Address: a host name or IP address, e.g. 192.168.1.50")
    if not re.match(r"^[a-z_][a-z0-9_.-]{0,31}$", machine["user"]):
        raise ValueError("User: the Linux user name on that machine, e.g. macenc")
    if not re.match(r"^/[\w./-]+$", machine["tmp"]) or machine["tmp"] in ("/", "/tmp", "/home"):
        raise ValueError("Scratch folder: a full path on that machine with room for one movie, e.g. /mnt/fast/macenc")
    # (1.48.3) An SSH key must live where SSH keys live and be owner-only: macenc's
    # own keys folder or ~/.ssh. Any other file (or a symlink out of those folders)
    # could make macenc log in with a key that was never meant for machines.
    key_path = Path(machine["key"]).expanduser()
    key_folders = (core.DATA / "keys", Path.home() / ".ssh")
    if not key_path.is_file() or not any(key_path.resolve().is_relative_to(folder.resolve()) for folder in key_folders):
        raise ValueError("SSH key must be a file in macenc's keys folder or in ~/.ssh. Use 'Create macenc's SSH key' first.")
    if os.stat(key_path).st_mode & 0o077:
        raise ValueError("SSH key must be owner-only (mode 600): run chmod 600 on the key file.")
    machine["key"] = str(key_path)
    return machine


def save_machine(data):
    cfg = core.load_config()
    all_machines = dict(core.machines(cfg))
    machine_id = data.get("id")
    if machine_id and machine_id not in all_machines:
        raise ValueError("Unknown machine.")
    machine = machine_from(data, all_machines.get(machine_id))
    if not machine_id:
        base = SLUG.sub("-", machine["name"].lower()).strip("-") or "machine"
        machine_id, i = base, 2
        while machine_id in all_machines:
            machine_id, i = f"{base}-{i}", i + 1
    all_machines[machine_id] = machine
    cfg["machines"] = all_machines
    cfg.setdefault("workers", core.workers(cfg))
    core.save_config(cfg)
    core.audit("machine saved", machine_id)
    return machine_id


def remove_machine(mid):
    cfg = core.load_config()
    all_machines = dict(core.machines(cfg))
    if mid not in all_machines or all_machines[mid]["type"] == "local":
        raise ValueError("This machine can't be removed.")
    if any(worker["machine"] == mid for worker in core.workers(cfg).values()):
        raise ValueError("Stop using its GPUs first (untick them).")
    all_machines.pop(mid)
    cfg["machines"] = all_machines
    core.save_config(cfg)
    core.audit("machine removed", mid)
    return "Machine removed."


def add_worker(mid, uuid):
    cfg = core.load_config()
    all_machines, all_workers = core.machines(cfg), dict(core.workers(cfg))
    if mid not in all_machines:
        raise ValueError("Unknown machine.")
    gpus = core.detect_gpus(mid, cfg)
    gpu = next((gpu for gpu in gpus if gpu["uuid"] == uuid), None)
    if not gpu:
        raise ValueError("That GPU isn't on the machine any more. Detect again.")
    if gpu["worker"]:
        raise ValueError(f"That GPU is already used by worker {gpu['worker']}.")
    base = SLUG.sub("-", f"{mid}-{gpu['name']}".lower()).strip("-")
    worker_id, i = base, 2
    while worker_id in all_workers:
        worker_id, i = f"{base}-{i}", i + 1
    all_workers[worker_id] = {"machine": mid, "gpu_uuid": uuid, "gpu_name": gpu["name"], "unit": f"media-encode@{worker_id}.service"}
    cfg["workers"] = all_workers
    cfg.setdefault("machines", all_machines)
    cfg["power"]["extra_watts"].setdefault(worker_id, 40 if all_machines[mid]["type"] == "local" else 60)
    core.save_config(cfg)
    systemctl("daemon-reload")
    ENCODER.invalidate()
    return worker_id


def remove_worker(wid):
    cfg = core.load_config()
    all_workers = dict(core.workers(cfg))
    if wid not in all_workers:
        raise ValueError("Unknown worker.")
    if systemctl("is-active", all_workers[wid]["unit"]) == "active":
        raise ValueError("Stop this GPU first (Stop, or Stop after this file), then untick it.")
    if not all_workers[wid].get("cpu") and sum(1 for worker in all_workers.values() if not worker.get("cpu")) == 1:
        raise ValueError("Keep at least one GPU.")
    systemctl("disable", all_workers[wid]["unit"])
    all_workers.pop(wid)
    cfg["workers"] = all_workers
    cfg.setdefault("machines", core.machines(cfg))
    core.save_config(cfg)
    ENCODER.invalidate()
    return "GPU no longer used for encoding."


def set_cpu_worker(turn_on):
    """Settings → GPUs & machines → CPU worker for music (1.46.0). On: a worker with no graphics card is
    added on this PC; from then on it does all the music and the GPU workers keep to movies and TV.
    Off: it is removed (stop it first) and the GPU workers of this PC take music again."""
    cfg = core.load_config()
    all_machines, all_workers = core.machines(cfg), dict(core.workers(cfg))
    worker_id = core.CPU_WORKER_ID
    if turn_on:
        if worker_id in all_workers:
            return "The CPU music worker is already set up. Press Start on it on the Dashboard."
        local_machine = next((machine_id for machine_id, machine in all_machines.items() if machine["type"] == "local"), None)
        if not local_machine:
            raise ValueError("This PC isn't in the machine list.")
        all_workers[worker_id] = {"machine": local_machine, "cpu": True, "gpu_name": "CPU",
                                  "unit": f"media-encode@{worker_id}.service"}
        cfg["workers"] = all_workers
        cfg.setdefault("machines", all_machines)
        core.save_config(cfg)
        systemctl("daemon-reload")
        ENCODER.invalidate()
        return ("CPU music worker added. Press Start on it (Dashboard → Encoding now). From now on it encodes all the "
                "music and the GPUs keep to movies and TV.")
    if worker_id not in all_workers:
        return "There is no CPU music worker."
    if systemctl("is-active", all_workers[worker_id]["unit"]) == "active":
        raise ValueError("Stop the CPU music worker first (Dashboard → Encoding now → Stop), then switch it off.")
    systemctl("disable", all_workers[worker_id]["unit"])
    all_workers.pop(worker_id)
    cfg["workers"] = all_workers
    core.save_config(cfg)
    ENCODER.invalidate()
    return "CPU music worker removed. This PC's GPU workers encode music again."


def set_worker_gpu(wid, uuid):
    """Pick which GPU an existing worker uses (e.g. one added before GPUs were detected)."""
    cfg = core.load_config()
    all_workers = dict(core.workers(cfg))
    if wid not in all_workers:
        raise ValueError("Unknown worker.")
    gpu = next((gpu for gpu in core.detect_gpus(all_workers[wid]["machine"], cfg) if gpu["uuid"] == uuid), None)
    if not gpu or (gpu["worker"] and gpu["worker"] != wid):
        raise ValueError("That GPU isn't available.")
    all_workers[wid] = dict(all_workers[wid], gpu_uuid=uuid, gpu_name=gpu["name"])
    cfg["workers"] = all_workers
    core.save_config(cfg)
    return "GPU set. It applies from the next start of this worker."


# ---------------------------------------------------------------- email ---
def log_events(since):
    """Finished / skipped / failed files from encode.log since a time."""
    done, problems, current = [], [], {}
    line_pattern = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) \[(\w+)\] (.*)$")
    try:
        lines = core.LOG.read_text(errors="replace").splitlines()[-20000:]
    except OSError:
        lines = []
    for line in lines:
        match = line_pattern.match(line)
        if not match:
            continue
        when = dt.datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S").timestamp()
        worker, message = match.group(2), match.group(3)
        if message.startswith("ENCODE "):
            current[worker] = message.split("] ", 1)[-1]
        if when < since:
            continue
        if message.startswith("DONE "):
            done.append((when, worker, current.get(worker, "?"), message[5:]))
        elif message.startswith(("SKIP", "FAIL", "!!!")):
            problems.append((when, worker, current.get(worker, ""), message))
    return done, problems


def build_report_email():
    status = ENCODER.status()
    since = time.time() - 86400
    done, problems = log_events(since)
    totals = status["summary"]
    as_gb = lambda b: f"{b / 1e9:.1f} GB"
    lines = [f"macenc daily report – {dt.datetime.now():%A %d %B %Y, %H:%M}", ""]
    lines.append(f"Last 24 hours: {len(done)} file(s) finished, {len(problems)} skipped or failed.")
    for when, worker, path, sizes in done:
        lines.append(f"  ✓ {dt.datetime.fromtimestamp(when):%H:%M} [{worker}] {os.path.basename(path)}  ({sizes})")
    for when, worker, path, message in problems:
        lines.append(f"  ! {dt.datetime.fromtimestamp(when):%H:%M} [{worker}] {message}  {os.path.basename(path)}")
    lines += ["", "Workers:"]
    for worker in status["workers"]:
        current = worker["current"]
        extra = f" – {current['name']} {current.get('percent', 0)}%" if current else ""
        lines.append(f"  {worker['card']}: {worker['state']}{extra}")
    lines += ["", f"Total saved: {as_gb(totals['before'] - totals['after'])} ({as_gb(totals['before'])} -> {as_gb(totals['after'])})",
              f"Finished {totals['done']}, skipped {totals['skipped']}, waiting in backlog {status['backlog_count']}, queued {len(status['queue'])}."]
    try:
        power_summary = power.summary()
        currency = power_summary["currency"]
        lines.append(f"Electricity: today {currency}{power_summary['today']['cost']:.2f} ({power_summary['today']['kwh']:.1f} kWh), "
                     f"this week {currency}{power_summary['week']['cost']:.2f}, total {currency}{power_summary['total']['cost']:.2f}"
                     + (f", about {currency}{power_summary['per_movie_avg']:.2f} per file" if power_summary["per_movie_avg"] else ""))
    except Exception:
        pass
    for disk in status["system"]["disks"]:
        lines.append(f"Free on {disk['path']}: {as_gb(disk['free'])}")
    return f"macenc: {len(done)} finished, {as_gb(totals['before'] - totals['after'])} saved so far", "\n".join(lines)


def send_mail(subject, body, cfg=None):
    """Kept here for the old callers; the code is macenc_core.send_mail (features use it too)."""
    return core.send_mail(subject, body, cfg)


def popularity_scheduler():
    """Every 5 minutes: give new Radarr/Sonarr movies and shows the 4K or 1080p profile (Settings → Popularity)."""
    import arr_popularity
    while True:
        time.sleep(300)
        try:
            arr_popularity.pick_profiles()
        except Exception as e:
            print(f"popularity check failed: {e}", flush=True)


def guard_scheduler():
    """Every 15 s: pause a GPU's encode when it's too hot or Plex transcodes on it, and continue it
    afterwards (macenc_guard.py). Every minute: let Plex analyse new files (intro/credit markers)."""
    last_markers = 0
    while True:
        time.sleep(15)
        try:
            cfg = core.load_config()
            gpus = STATS.local_gpus() + STATS.remote_gpus()
            for message in guard.tick({name: worker_gpu(name, gpus, cfg) for name in worker_map()}):
                core.log_line(message)
                ENCODER.invalidate()
            if time.time() - last_markers > 60:
                last_markers = time.time()
                for message in core.plex_analyze_due():
                    core.log_line(message)
        except Exception as e:
            print("guard:", e, flush=True)


def backup_scheduler():
    """Back up the settings and database once a night at the chosen time (macenc_backup.py)."""
    while True:
        time.sleep(60)
        try:
            cfg = core.load_config()
            if not cfg["backup"].get("enabled", True):
                continue
            now = dt.datetime.now()
            hour, minute = map(int, cfg["backup"]["time"].split(":"))
            with core.db() as con:
                last = float(core.meta_get(con, "last_backup", 0) or 0)
            if (now.hour, now.minute) < (hour, minute) or dt.date.fromtimestamp(last) == now.date():
                continue
            core.log_line(backup.backup_now(cfg))
            ENCODER.history_cache["at"] = 0
        except Exception as e:
            core.log_line(f"Backup failed: {e}")
            time.sleep(3600)                    # don't retry every minute


def mail_scheduler():
    """Send the daily report once a day at the chosen time."""
    while True:
        time.sleep(30)
        try:
            cfg = core.load_config()
            if not cfg["mail"]["enabled"]:
                continue
            now = dt.datetime.now()
            send_hour, send_minute = map(int, cfg["mail"]["time"].split(":"))
            today = now.strftime("%Y-%m-%d")
            with core.db() as con:
                if core.meta_get(con, "mail_last_sent", "").startswith(today) or (now.hour, now.minute) < (send_hour, send_minute):
                    continue
            try:
                send_mail(*build_report_email(), cfg)
                with core.db() as con:
                    core.meta_set(con, "mail_last_sent", now.strftime("%Y-%m-%d %H:%M"))
                    core.meta_set(con, "mail_last_error", "")
            except Exception as e:
                with core.db() as con:   # don't retry all day: try again tomorrow
                    core.meta_set(con, "mail_last_sent", today + " (failed)")
                    core.meta_set(con, "mail_last_error", f"{now:%Y-%m-%d %H:%M} {type(e).__name__}: {e}"[:300])
        except Exception:
            pass


# ---------------------------------------------------------------- server ---
def is_home_network(ip):
    try:
        address = ipaddress.ip_address(ip)
        return address.is_loopback or address.is_private
    except ValueError:
        return False


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "macenc"

    def log_message(self, fmt, *args):
        pass

    def via_tunnel(self):
        return any(header in self.headers for header in ("Cf-Connecting-Ip", "Cf-Ray", "X-Forwarded-For"))

    def remote_ip(self):
        """Real visitor address; proxy headers count only from trusted proxies (Settings → Security)."""
        # not cached: one kept-alive connection from a proxy can carry several visitors
        return security.client_ip(self.client_address[0], self.headers or {},
                                  core.load_config()["security"]["trusted_proxies"])

    def access(self, code, size):
        try:
            if not core.load_config()["security"]["access_log"]:
                return
            session_token = self.token() if self.headers else None
            user = ACCOUNTS.username() if session_token and ACCOUNTS.valid(session_token) else "-"
            request_headers = self.headers or {}
            security.access_log(self.remote_ip(), user, getattr(self, "requestline", ""), code, size,
                                request_headers.get("Referer", ""), request_headers.get("User-Agent", ""))
        except Exception:
            pass

    def send_error(self, code, message=None, explain=None):
        super().send_error(code, message, explain)
        self.access(code, 0)

    def blocked(self):
        """True (and answered) if CrowdSec has banned this visitor."""
        if BOUNCER.banned(self.remote_ip(), core.load_config()):
            self.send(403, {"error": "Blocked."})
            return True
        return False

    def token(self):
        for part in (self.headers.get("Cookie", "") if self.headers else "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "macenc_session":
                return v
        return None

    def send(self, code, body, ctype="application/json", headers=()):
        data = body if isinstance(body, bytes) else (
            json.dumps(body).encode() if ctype == "application/json" else body.encode())
        self.send_response(code)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if "json" in ctype or "html" in ctype else ""))
        self.send_header("Content-Length", str(len(data)))
        if not any(k == "Cache-Control" for k, _ in headers):
            self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        # Scripts are external files only (1.54.0: index.html's code is in
        # app-head.js / app.js, so script-src needs no 'unsafe-inline'). Inline
        # style= attributes are still used all over the page, so style-src keeps it.
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; "
                         "object-src 'none'; base-uri 'self'")
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)
        self.access(code, len(data))

    def body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length > 100_000:
            raise ValueError("Request too large.")
        return json.loads(self.rfile.read(length) or b"{}")

    def peer_is_trusted(self):
        """True when this connection comes from a trusted proxy (Settings → Security),
        the same rule security.client_ip() uses for forwarded headers. (1.48.5)"""
        try:
            addr = ipaddress.ip_address(self.client_address[0])
        except (ValueError, IndexError):
            return False
        for network_text in core.load_config()["security"]["trusted_proxies"]:
            try:
                if addr in ipaddress.ip_network(network_text, strict=False):
                    return True
            except ValueError:
                pass
        return False

    def session_cookie(self, token, max_age):
        # (1.48.5) Only trust X-Forwarded-Proto from a trusted proxy: anyone
        # connecting directly could forge it and claim their connection is HTTPS.
        secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" and self.peer_is_trusted() else ""
        return ("Set-Cookie", f"macenc_session={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={max_age}{secure}")

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if self.blocked():
            return
        if path == "/api/captcha":
            captcha_id, svg = CAPTCHA.new()
            return self.send(200, {"id": captcha_id, "svg": svg})
        if path in ("/", "/index.html"):
            return self.send(200, (WEB / "index.html").read_text(), "text/html")
        if path.startswith("/brand/"):
            # The app icon and logo. Only the files listed in BRAND_FILES are served, so no other file can be
            # reached; the login page needs them too, so they are served before the login check.
            file_name = path[len("/brand/"):]
            if file_name not in BRAND_FILES or not (WEB / "brand" / file_name).is_file():
                return self.send(404, {"error": "Not found."})
            return self.send(200, (WEB / "brand" / file_name).read_bytes(), BRAND_FILES[file_name],
                             headers=[("Cache-Control", "public, max-age=86400")])
        if path in APP_FILES:
            file_name, ctype = APP_FILES[path]
            if not (WEB / file_name).is_file():
                return self.send(404, {"error": "Not found."})
            return self.send(200, (WEB / file_name).read_bytes(), ctype)
        if path == "/api/session":
            return self.send(200, {"account": ACCOUNTS.exists(), "logged_in": ACCOUNTS.valid(self.token()),
                                   "view": view_mode() if ACCOUNTS.valid(self.token()) else None,
                                   "version": core.VERSION, "owner": core.load_config()["about"]["owner"],
                                   "setup_allowed": is_home_network(self.client_address[0]) and not self.via_tunnel()})
        public_route = features.route("PUBLIC", path)
        if public_route:                      # a feature route anyone may call (e.g. /api/health)
            result = public_route(urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query),
                                  ACCOUNTS.valid(self.token()), self.headers)
            code, body = result if isinstance(result, tuple) else (200, result)
            if isinstance(body, features.Raw):    # not JSON: a picture, a CSV file, the app manifest
                return self.send(code, body.body, body.content_type, headers=body.headers or [("Cache-Control", "no-store")])
            return self.send(code, body, headers=[("Cache-Control", "no-store")])
        if not ACCOUNTS.valid(self.token()):
            return self.send(401, {"error": "Please log in."})
        if path == "/api/status":
            return self.send(200, ENCODER.status())
        if path == "/api/backlog":
            return self.send(200, {"items": ENCODER.backlog()})
        if path == "/api/history":            # finish estimate, savings chart, quality scores, backups
            return self.send(200, dict(ENCODER.history(), audio_survey=ENCODER.audio_survey))
        if path == "/api/arr/x265":
            return self.send(200, {"profiles": arr_extras.x265_status()})
        if path.startswith("/features/"):     # the page parts of features (web/features/<name>.html/.js/.css)
            found = features.web_file(path[len("/features/"):])
            if not found:
                return self.send(404, {"error": "Not found."})
            return self.send(200, found[0], found[1], headers=[("Cache-Control", "no-cache")])
        if path == "/api/features":           # what features/ adds: tabs, settings cards
            # "version": the page adds it to the address of every feature file (music.js?v=1.46.2), so a browser
            # or a proxy that keeps files for hours (Cloudflare's Browser Cache TTL) never runs an old copy
            # with a newer page. (1.46.2)
            return self.send(200, {"features": [feature.public() for feature in features.all_features().values()],
                                   "errors": features.load_errors(), "version": core.VERSION})
        feature_route = features.route("GET", path)
        if feature_route:                     # a route of a feature in features/ (logged-in users only)
            try:
                result = feature_route(urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query))
                code = 200
                if isinstance(result, tuple):     # (status, body): a redirect, e.g. an OAuth login (1.56.0)
                    code, result = result
                if isinstance(result, features.Raw):  # not JSON: a picture, a CSV file, a redirect
                    return self.send(code, result.body, result.content_type, headers=result.headers)
                return self.send(code, result)
            except ValueError as error:
                return self.send(400, {"error": str(error)})
            except LookupError as error:          # nothing there (e.g. no cover for this album): 404
                return self.send(404, {"error": str(error) or "Not found."})
        if path == "/api/movies":
            try:
                return self.send(200, {"items": library.movies()})
            except library.LibraryError as e:
                return self.send(200, {"items": [], "error": str(e)})
        if path == "/api/security/files":
            return self.send(200, security.protection_files())
        if path == "/api/requirements":
            return self.send(200, {"items": requirements.checks(), "os": platform_name()})
        if path == "/api/shows":
            try:
                return self.send(200, {"items": library.shows()})
            except library.LibraryError as e:
                return self.send(200, {"items": [], "error": str(e)})
        if path == "/api/poster":
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            local_route = features.route("GET", "/api/local-poster") if "local" in query else None
            if local_route:                    # a poster made without Radarr/Sonarr (features/local_posters.py)
                try:
                    picture = local_route(query)
                    return self.send(200, picture.body, picture.content_type, headers=picture.headers)
                except (ValueError, OSError, subprocess.SubprocessError):
                    return self.send(404, b"", "image/png")
            app = "sonarr" if query.get("tv", [""])[0] == "1" else "radarr"
            wide = query.get("art", [""])[0] == "fanart"      # wide background picture (1.27.0)
            try:
                if wide:
                    image = library.backdrop(int(query.get("id", ["0"])[0]), app=app)
                else:
                    image = library.poster(int(query.get("id", ["0"])[0]), query.get("s", ["medium"])[0], app=app)
            except (library.LibraryError, ValueError, OSError, subprocess.SubprocessError):
                return self.send(404, b"", "image/png")
            return self.send(200, image, "image/jpeg" if wide else "image/png",
                             headers=[("Cache-Control", "private, max-age=604800")])
        if path == "/api/settings":
            return self.send(200, public_settings())
        if path == "/api/about":
            changelog = (APP / "CHANGELOG.md").read_text() if (APP / "CHANGELOG.md").exists() else ""
            return self.send(200, {"version": core.VERSION, "owner": core.load_config()["about"]["owner"],
                                   "changelog": changelog})
        if path == "/api/machines":
            return self.send(200, machines_info())
        if path == "/api/guides":
            return self.send(200, guides.guides())
        if path == "/api/power":
            return self.send(200, power.summary())
        if path == "/api/ai/job":
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            try:
                return self.send(200, ai.job((query.get("id") or [""])[0]))
            except ValueError as e:
                return self.send(404, {"error": str(e)})
        self.send(404, {"error": "Not found."})

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        if self.blocked():
            return
        if self.headers.get("X-Macenc") != "1":       # CSRF guard: only our page sends this header
            return self.send(403, {"error": "Forbidden."})
        try:
            data = self.body()
            ip = self.remote_ip()
            if path == "/api/setup":
                if ACCOUNTS.exists():
                    return self.send(409, {"error": "The account already exists."})
                if not is_home_network(self.client_address[0]) or self.via_tunnel():
                    return self.send(403, {"error": "Create the account from your home network first."})
                user, password = (data.get("username") or "").strip(), data.get("password") or ""
                if not re.match(r"^[\w.@-]{3,40}$", user):
                    return self.send(400, {"error": "Username: 3-40 letters, numbers or . _ - @"})
                if password_problem(password):
                    return self.send(400, {"error": password_problem(password)})
                ACCOUNTS.save(user, password)
                new_install_defaults()
                return self.send(200, {"ok": True}, headers=[self.session_cookie(ACCOUNTS.new_session(), SESSION_HOURS * 3600)])
            if path == "/api/login":
                if not ACCOUNTS.exists():
                    return self.send(409, {"error": "No account yet."})
                user = data.get("username") or ""
                cfg = core.load_config()
                if ACCOUNTS.too_many_failures(ip):
                    security.auth_log("blocked", ip, user, "too-many-tries")
                    return self.send(429, {"error": "Too many tries. Wait 5 minutes.", "need_captcha": True})
                if ACCOUNTS.needs_captcha(ip, cfg) and not CAPTCHA.check(data.get("captcha_id"), data.get("captcha")):
                    if data.get("captcha_id"):
                        ACCOUNTS.failed(ip)
                        security.auth_log("failure", ip, user, "captcha")
                    return self.send(401, {"error": "Type the letters from the picture." if not data.get("captcha_id")
                                           else "The letters didn't match. Try the new picture.", "need_captcha": True})
                if not ACCOUNTS.check(user, data.get("password") or ""):
                    ACCOUNTS.failed(ip)
                    security.auth_log("failure", ip, user, "password")
                    time.sleep(1)
                    return self.send(401, {"error": "Wrong username or password.",
                                           "need_captcha": ACCOUNTS.needs_captcha(ip, cfg)})
                if ACCOUNTS.twofa():
                    code = (data.get("code") or "").strip()
                    if not code:
                        return self.send(200, {"need_2fa": True})
                    method_used = ACCOUNTS.check_second(code)
                    if not method_used:
                        ACCOUNTS.failed(ip)
                        security.auth_log("failure", ip, user, "2fa")
                        time.sleep(1)
                        return self.send(401, {"error": "Wrong or expired code.", "need_2fa": True,
                                               "need_captcha": ACCOUNTS.needs_captcha(ip, cfg)})
                    if method_used == "recovery":
                        security.auth_log("recovery-code-used", ip, user)
                ACCOUNTS.succeeded(ip)
                security.auth_log("success", ip, user)
                return self.send(200, {"ok": True}, headers=[self.session_cookie(ACCOUNTS.new_session(), SESSION_HOURS * 3600)])
            if path == "/api/logout":
                ACCOUNTS.end(self.token())
                return self.send(200, {"ok": True}, headers=[self.session_cookie("", 0)])
            if not ACCOUNTS.valid(self.token()):
                return self.send(401, {"error": "Please log in."})
            feature_route = features.route("POST", path)
            if feature_route:                 # a route of a feature in features/
                return self.send(200, feature_route(data))

            if path == "/api/account/password":
                if ACCOUNTS.too_many_failures(ip):
                    return self.send(429, {"error": "Too many tries. Wait 5 minutes."})
                if not ACCOUNTS.check(ACCOUNTS.username(), data.get("current") or ""):
                    ACCOUNTS.failed(ip)
                    security.auth_log("failure", ip, ACCOUNTS.username(), "password-change")
                    return self.send(400, {"error": "Current password is wrong."})
                new = data.get("new") or ""
                if password_problem(new):
                    return self.send(400, {"error": password_problem(new)})
                ACCOUNTS.save(ACCOUNTS.username(), new)
                core.audit("password changed", ACCOUNTS.username())
                ACCOUNTS.end(everyone=True)          # log out every other browser
                return self.send(200, {"message": "Password changed. Other browsers were logged out."},
                                 headers=[self.session_cookie(ACCOUNTS.new_session(), SESSION_HOURS * 3600)])
            if path == "/api/2fa/start":
                if not ACCOUNTS.check(ACCOUNTS.username(), data.get("password") or ""):
                    ACCOUNTS.failed(ip)
                    security.auth_log("failure", ip, ACCOUNTS.username(), "password-2fa-setup")
                    return self.send(400, {"error": "Password is wrong."})
                secret = security.totp_secret()
                ACCOUNTS.pending_2fa[self.token()] = (secret, time.time() + 900)
                setup_uri = security.totp_uri(secret, ACCOUNTS.username())
                return self.send(200, {"secret": " ".join(secret[i:i + 4] for i in range(0, len(secret), 4)),
                                       "uri": setup_uri, "qr": security.qr_svg(setup_uri)})
            if path == "/api/2fa/enable":
                secret, expires_at = ACCOUNTS.pending_2fa.get(self.token(), ("", 0))
                if not secret or expires_at < time.time():
                    return self.send(400, {"error": "Start again: the setup expired."})
                step = security.totp_check(secret, data.get("code"))
                if not step:
                    return self.send(400, {"error": "That code doesn't match. Check the phone's clock and try the next code."})
                codes, hashes = security.recovery_codes()
                ACCOUNTS.set_twofa(secret, hashes, step)
                ACCOUNTS.pending_2fa.pop(self.token(), None)
                core.audit("2fa enabled", ACCOUNTS.username())
                security.auth_log("2fa-enabled", ip, ACCOUNTS.username())
                return self.send(200, {"message": "Two-factor login is on.", "recovery": codes})
            if path == "/api/2fa/disable":
                if not ACCOUNTS.check(ACCOUNTS.username(), data.get("password") or ""):
                    ACCOUNTS.failed(ip)
                    return self.send(400, {"error": "Password is wrong."})
                if ACCOUNTS.twofa() and not ACCOUNTS.check_second(data.get("code") or ""):
                    ACCOUNTS.failed(ip)
                    return self.send(400, {"error": "Wrong code."})
                ACCOUNTS.clear_twofa()
                core.audit("2fa disabled", ACCOUNTS.username())
                security.auth_log("2fa-disabled", ip, ACCOUNTS.username())
                return self.send(200, {"message": "Two-factor login is off."})
            if path == "/api/security/crowdsec-test":
                cfg = core.load_config()
                if data.get("url"):
                    cfg["security"]["crowdsec"]["url"] = data["url"].strip().rstrip("/")
                if data.get("api_key"):
                    cfg["security"]["crowdsec"]["api_key"] = data["api_key"].strip()
                if not cfg["security"]["crowdsec"]["api_key"]:
                    return self.send(400, {"error": "Paste the bouncer key first."})
                return self.send(200, {"message": BOUNCER.test(cfg)})
            if path == "/api/movies/delete":
                if (data.get("confirm") or "") != "DELETE":
                    return self.send(400, {"error": "Not confirmed."})
                message = library.delete(int(data.get("id")), bool(data.get("exclude", True)))
                ENCODER.invalidate()
                return self.send(200, {"message": message})
            if path == "/api/movies/plex":
                return self.send(200, {"message": library.plex_rescan(int(data.get("id")))})
            if path == "/api/shows/delete":
                if (data.get("confirm") or "") != "DELETE":
                    return self.send(400, {"error": "Not confirmed."})
                message = library.delete_show(int(data.get("id")), bool(data.get("exclude", True)))
                ENCODER.invalidate()
                return self.send(200, {"message": message})
            if path == "/api/shows/queue":
                message = library.queue_show(int(data.get("id")))
                ENCODER.backlog_cache["at"] = 0
                ENCODER.invalidate()
                return self.send(200, {"message": message})
            if path == "/api/shows/plex":
                return self.send(200, {"message": library.plex_rescan_show(int(data.get("id")))})
            if path == "/api/shows/refresh":
                library.invalidate_tv()
                return self.send(200, {"message": "Reloaded from Sonarr."})
            if path == "/api/movies/refresh":
                library.invalidate()
                return self.send(200, {"message": "Reloaded from Radarr."})
            if path == "/api/queue/add":
                return self.send(200, {"message": ENCODER.add(data.get("file") or "")})
            if path == "/api/queue/remove":
                count = core.queue_remove(int(data.get("id")))
                ENCODER.invalidate()
                return self.send(200, {"message": "Removed from the queue." if count else "It was already picked up."})
            if path == "/api/queue/top":
                count = core.queue_to_top(int(data.get("id")))
                ENCODER.invalidate()
                return self.send(200, {"message": "Moved to the top of the queue." if count else "It was already picked up."})
            if path == "/api/worker":
                return self.send(200, {"message": ENCODER.control(data.get("worker"), data.get("action"))})
            if path == "/api/settings":
                return self.send(200, {"message": update_settings(data)})
            if path == "/api/guides/compose":
                return self.send(200, {"yaml": guides.compose(data.get("apps") or [], data.get("apps_folder"), data.get("downloads"))})
            if path == "/api/guides/save":
                target = guides.save_compose(data.get("folder"), data.get("apps") or [], data.get("apps_folder"), data.get("downloads"))
                return self.send(200, {"message": f"Saved {target}. Start it there with: sudo docker compose up -d", "path": target})
            if path == "/api/setup/wizard":
                cfg = core.load_config()
                cfg["setup"]["wizard_done"] = bool(data.get("done", True))
                core.save_config(cfg)
                return self.send(200, {"message": "Setup finished." if cfg["setup"]["wizard_done"] else "The Setup wizard will open next time."})
            if path == "/api/folders":
                return self.send(200, browse_folders(data.get("path")))
            if path == "/api/folders/new":
                return self.send(200, {"path": make_folder(data.get("parent") or "/", data.get("name"))})
            if path == "/api/web/port":
                return self.send(200, change_port(data.get("port")))
            if path == "/api/requirements/toggle":
                return self.send(200, {"message": toggle_requirement(data.get("setting"), bool(data.get("on")))})
            if path == "/api/scan/quick":
                count = core.quick_scan()
                ENCODER.invalidate()
                return self.send(200, {"message": f"Scan finished: {count} new or changed file(s) queued."})
            if path == "/api/scan/full":
                return self.send(200, {"message": ENCODER.start_full_rescan()})
            if path == "/api/scan/audio":
                return self.send(200, {"message": ENCODER.start_audio_survey()})
            if path == "/api/backup/now":
                message = backup.backup_now()
                ENCODER.history_cache["at"] = 0
                return self.send(200, {"message": message})
            if path == "/api/arr/tag-all":
                messages = arr_extras.tag_encoded(list(core.read_done()))
                return self.send(200, {"message": " · ".join(messages) or "Nothing to tag (Radarr/Sonarr not set up?)."})
            if path == "/api/ai/models":
                cfg = core.load_config()
                url = (data.get("url") or cfg["ai"]["url"] or "").strip().rstrip("/")
                if not re.match(r"^https?://", url):
                    raise ValueError("Enter the AI server address first (http://…).")
                key = (data.get("api_key") or "").strip() or ai._api_key(cfg)
                models = ai.list_models(url, key)
                return self.send(200, {"models": models, "local": ai.is_local(url),
                                       "message": f"Found {len(models)} model(s)." if models else "The server lists no models."})
            if path == "/api/plex/pin":
                return self.send(200, core.plex_pin_create())
            if path == "/api/plex/pin/check":
                done = core.plex_pin_check(data.get("id"), data.get("code") or "")
                return self.send(200, {"done": done})
            if path == "/api/plex/servers":
                return self.send(200, {"servers": [{k: v for k, v in plex_server.items() if k != "token"}
                                                   for plex_server in core.plex_servers()]})
            if path == "/api/plex/use":
                cfg = core.load_config()
                url = (data.get("url") or "").strip().rstrip("/")
                if not re.match(r"^https?://", url):
                    raise ValueError("Pick one of the server's addresses.")
                cfg["plex"]["url"] = url
                server = next((plex_server for plex_server in core.plex_servers(cfg) if plex_server["name"] == data.get("name")), None)
                if server and server.get("token"):      # each server has its own access token
                    cfg["plex"]["token"] = server["token"]
                cfg["plex"]["enabled"] = True
                core.save_config(cfg)
                sections = core.plex_sections(cfg)
                return self.send(200, {"message": f"Using {url}: {len(sections)} libraries found. Plex refresh is on."})
            if path == "/api/plex/test":
                cfg = core.load_config()
                if data.get("url"):
                    cfg["plex"]["url"] = data["url"].strip().rstrip("/")
                if data.get("token"):
                    cfg["plex"]["token"] = data["token"].strip()
                if not cfg["plex"]["token"]:
                    raise ValueError("Enter the Plex token first.")
                sections = core.plex_sections(cfg)
                covered = [f for f in core.watch_folders()
                           if any(f == location or f.startswith(location.rstrip("/") + "/") or location.startswith(f + "/")
                                  for section in sections for location in section["locations"])]
                return self.send(200, {"message": f"Connected. {len(sections)} libraries: " +
                                       ", ".join(section["title"] for section in sections) +
                                       f". Watch folders Plex also uses: {len(covered)} of {len(core.watch_folders())}."})
            if path == "/api/machines/detect":
                return self.send(200, {"gpus": core.detect_gpus(data.get("machine") or "")})
            if path == "/api/machines/save":
                machine_id = save_machine(data)
                return self.send(200, {"id": machine_id, "message": "Machine saved. Press Test, then Detect GPUs."})
            if path == "/api/machines/test":
                if data.get("host"):
                    machine = machine_from(data)
                elif data.get("machine") in core.machines():
                    machine = core.machines()[data["machine"]]
                else:
                    raise ValueError("Unknown machine.")
                checks = core.test_machine(machine)
                return self.send(200, {"checks": [{"name": count, "ok": ok, "detail": detail} for count, ok, detail in checks]})
            if path == "/api/machines/remove":
                return self.send(200, {"message": remove_machine(data.get("id"))})
            if path == "/api/machines/install-key":
                host, user = (data.get("host") or "").strip(), (data.get("user") or "").strip()
                if not re.match(r"^[A-Za-z0-9.-]+$", host) or not re.match(r"^[a-z_][a-z0-9_.-]{0,31}$", user):
                    raise ValueError("Fill in the address and user first.")
                return self.send(200, {"message": core.install_key_with_password(
                    host, int(data.get("port") or 22), user, data.get("password") or "")})
            if path == "/api/ssh/key":
                return self.send(200, {"pubkey": core.ensure_app_key(), "message": "SSH key ready."})
            if path == "/api/workers/add":
                worker_id = add_worker(data.get("machine"), data.get("gpu_uuid"))
                return self.send(200, {"id": worker_id, "message": f"Added worker {worker_id}. Press Start on it when you want it to encode."})
            if path == "/api/workers/remove":
                return self.send(200, {"message": remove_worker(data.get("id"))})
            if path == "/api/workers/cpu":
                return self.send(200, {"message": set_cpu_worker(bool(data.get("on")))})
            if path == "/api/workers/gpu":
                return self.send(200, {"message": set_worker_gpu(data.get("id"), data.get("gpu_uuid"))})
            if path == "/api/workers/autostart":
                unit = core.workers().get(data.get("id"), {}).get("unit")
                if not unit:
                    raise ValueError("Unknown worker.")
                systemctl("enable" if data.get("on") else "disable", unit)
                return self.send(200, {"message": "Starts automatically at boot." if data.get("on") else "Won't start at boot."})
            if path == "/api/ai/ask":
                history = data.get("history") if isinstance(data.get("history"), list) else []
                return self.send(200, {"id": ai.ask(data.get("question"), history, str(data.get("context") or "")[:1000],
                                                    bool(data.get("web", True)))})
            if path == "/api/power/estimate":
                count = power.backfill_estimates()
                return self.send(200, {"message": f"Estimated the cost of {count} earlier encode(s) from their encode times."})
            if path == "/api/ai/test":
                cfg = core.load_config()
                answer = ai.chat(cfg, [{"role": "user", "content": "Reply with just: OK"}], max_tokens=10, timeout=120)
                message = f"AI answered: {answer.strip()[:60]}"
                if cfg["ai"]["searxng"]:
                    message += f". SearXNG: {len(ai.search(cfg, 'test'))} results."
                return self.send(200, {"message": message})
            if path == "/api/arr/test":
                import arr_notify
                cfg = core.load_config()
                results = []
                for app in ("radarr", "sonarr"):
                    key = arr_notify.api_key(cfg, app)
                    if not key or not cfg["arr"][app]["url"]:
                        results.append(f"{app.title()}: not set up")
                        continue
                    try:
                        count = len(arr_notify.call(cfg["arr"][app]["url"], key, arr_notify.APPS[app][0]))
                        results.append(f"{app.title()}: connected, {count} {'movies' if app == 'radarr' else 'series'}")
                    except Exception as e:
                        results.append(f"{app.title()}: {type(e).__name__}: {e}"[:120])
                return self.send(200, {"message": ". ".join(results) + "."})
            if path == "/api/mail/test":
                send_mail(*build_report_email())
                return self.send(200, {"message": "Test email sent. Check your inbox (and spam folder)."})
            self.send(404, {"error": "Not found."})
        except ValueError as e:
            self.send(400, {"error": str(e)})
        except Exception as e:  # keep the server up; show a short reason
            self.send(500, {"error": f"{type(e).__name__}: {e}"[:300]})


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


if __name__ == "__main__":
    # A self-update writes a record before it restarts this dashboard. If the version it installed
    # cannot start, the record is still on disk — so look for it first and put the old files back,
    # rather than running half-updated. (features/self_update.py, 1.40.1)
    try:
        import importlib
        self_update = importlib.import_module("features.self_update")
        rolled_back = self_update.check_survived()
        if rolled_back:
            print(f"macenc: {rolled_back}", flush=True)
    except Exception:
        pass                                  # a broken features folder must not stop the dashboard
    port = int(os.environ.get("MACENC_WEB_PORT") or core.load_config()["web"]["port"])
    RUNNING_PORT = port
    threading.Thread(target=mail_scheduler, daemon=True).start()
    threading.Thread(target=power_sampler, daemon=True).start()
    threading.Thread(target=popularity_scheduler, daemon=True).start()
    threading.Thread(target=guard_scheduler, daemon=True).start()
    threading.Thread(target=backup_scheduler, daemon=True).start()
    # features/: the live worker state for features that need it, and their background jobs
    features.provide("workers", lambda: ENCODER.status()["workers"])
    features.provide("status", ENCODER.status)                 # the whole dashboard status (1.32.0: API access, stats)
    features.provide("backlog", ENCODER.backlog)
    threading.Thread(target=features.run_jobs_forever, kwargs={"log": lambda text: print(text, flush=True)}, daemon=True).start()
    print(f"macenc web on http://0.0.0.0:{port}", flush=True)
    # Reached the end of startup without falling over: this version came up. A pending update record is
    # only cleared once that has happened often enough (features/self_update.py, 1.40.1).
    try:
        importlib.import_module("features.self_update").note_survived()
    except Exception:
        pass
    Server(("0.0.0.0", port), Handler).serve_forever()
