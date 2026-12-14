#!/usr/bin/env python3
"""Login protection for the dashboard (standard library only):

  access_log / auth_log   log files in a format CrowdSec and fail2ban can read (logs/)
  Captcha                 picture captcha, shown after failed logins (no outside service)
  totp_*                  two-factor codes from an authenticator app (RFC 6238), plus recovery codes
  qr_svg                  QR code (for the authenticator app) as SVG
  CrowdSecBouncer         asks your CrowdSec for banned IPs, so bans work even through a Cloudflare tunnel
"""
import base64
import hashlib
import hmac
import ipaddress
import json
import os
import random
import secrets
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

sys_path = os.path.dirname(os.path.realpath(__file__))
import sys  # noqa: E402
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)
import macenc_core as core  # noqa: E402

LOGS = core.DATA / "logs"
ACCESS_LOG = LOGS / "access.log"
AUTH_LOG = LOGS / "auth.log"
MAX_LOG = 20 * 1024 * 1024          # rotate at 20 MB, keep one old copy (.1)
_log_lock = threading.Lock()


# ----------------------------------------------------------------- logs ---
def _write(path, line):
    with _log_lock:
        LOGS.mkdir(exist_ok=True)
        try:
            if path.stat().st_size > MAX_LOG:
                path.replace(path.with_suffix(path.suffix + ".1"))
        except FileNotFoundError:
            pass
        with open(path, "a") as f:
            f.write(line + "\n")


def _clean(s, limit=2000):
    """Make a client-supplied string safe for one log line (no quotes or control characters)."""
    s = str(s or "")[:limit]
    return "".join(c if 32 <= ord(c) < 127 and c not in '"\\' else f"\\x{ord(c) & 0xff:02x}" for c in s)


def access_log(ip, user, method_line, status, size, referer, agent):
    """Combined Log Format, the same as nginx/Apache: CrowdSec's nginx parser and fail2ban read it."""
    ts = time.strftime("%d/%b/%Y:%H:%M:%S %z")
    _write(ACCESS_LOG, f'{ip} - {_clean(user, 60) or "-"} [{ts}] "{_clean(method_line)}" {status} {size} '
                       f'"{_clean(referer) or "-"}" "{_clean(agent) or "-"}"')


def auth_log(event, ip, user="", reason=""):
    """One line per login event, e.g.
    2026-12-10T23:30:00+0000 macenc auth=failure ip=203.0.113.9 user="admin" reason=password"""
    ts = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    _write(AUTH_LOG, f'{ts} macenc auth={event} ip={ip} user="{_clean(user, 60)}"' + (f" reason={reason}" if reason else ""))


# ------------------------------------------------------------ client IP ---
def client_ip(peer, headers, trusted):
    """The real visitor address. Proxy headers (Cloudflare, nginx...) are believed only when the
    connection comes from a trusted proxy; anyone else could fake them."""
    try:
        addr = ipaddress.ip_address(peer)
    except ValueError:
        return peer
    trusted_networks = []
    for network_text in trusted:
        try:
            trusted_networks.append(ipaddress.ip_network(network_text, strict=False))
        except ValueError:
            pass
    if not any(addr in network for network in trusted_networks):
        return peer
    for header in ("Cf-Connecting-Ip", "X-Real-Ip"):
        header_value = (headers.get(header) or "").strip()
        if header_value:
            try:
                return str(ipaddress.ip_address(header_value))
            except ValueError:
                pass
    forwarded_chain = [hop.strip() for hop in (headers.get("X-Forwarded-For") or "").split(",") if hop.strip()]
    for hop in reversed(forwarded_chain):                 # right-most address that isn't one of our proxies
        try:
            address = ipaddress.ip_address(hop)
        except ValueError:
            break
        if not any(address in network for network in trusted_networks):
            return str(address)
    return peer


# -------------------------------------------------------------- captcha ---
class Captcha:
    CHARS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"   # no 0/O, 1/I/L

    def __init__(self):
        self.pending = {}                       # id -> (answer hash, expiry)
        self.lock = threading.Lock()

    def new(self):
        answer = "".join(secrets.choice(self.CHARS) for _ in range(5))
        captcha_id = secrets.token_urlsafe(16)
        with self.lock:
            now = time.time()
            self.pending = {k: v for k, v in self.pending.items() if v[1] > now}
            if len(self.pending) > 5000:        # flood guard
                self.pending.clear()
            self.pending[captcha_id] = (hashlib.sha256(answer.encode()).hexdigest(), now + 300)
        return captcha_id, self._svg(answer)

    def check(self, cid, answer):
        """True once per captcha (it is used up either way)."""
        with self.lock:
            item = self.pending.pop(cid or "", None)
        if not item or item[1] < time.time():
            return False
        return hmac.compare_digest(item[0], hashlib.sha256((answer or "").strip().upper().encode()).hexdigest())

    @staticmethod
    def _svg(text):
        rng = random.SystemRandom()
        width, height = 200, 64
        parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
                 f'<rect width="{width}" height="{height}" fill="#e9edf3"/>']
        for _ in range(7):
            parts.append(f'<path d="M{rng.randint(0, width)} {rng.randint(0, height)} Q{rng.randint(0, width)} {rng.randint(0, height)} '
                         f'{rng.randint(0, width)} {rng.randint(0, height)}" stroke="#{rng.randint(0x555555, 0x999999):06x}" '
                         f'stroke-width="{rng.uniform(1, 2.2):.1f}" fill="none"/>')
        for i, letter in enumerate(text):
            x, y = 22 + i * 36 + rng.randint(-5, 5), 44 + rng.randint(-8, 8)
            parts.append(f'<text x="{x}" y="{y}" font-family="monospace" font-weight="bold" font-size="{rng.randint(30, 38)}" '
                         f'fill="#{rng.randint(0x101010, 0x404060):06x}" transform="rotate({rng.randint(-28, 28)} {x + 10} {y - 12}) '
                         f'skewX({rng.randint(-12, 12)})">{letter}</text>')
        for _ in range(60):
            parts.append(f'<circle cx="{rng.randint(0, width)}" cy="{rng.randint(0, height)}" r="{rng.uniform(.6, 1.6):.1f}" '
                         f'fill="#{rng.randint(0x333333, 0x999999):06x}"/>')
        parts.append('</svg>')
        return "".join(parts)


# ------------------------------------------------------------------ 2FA ---
def totp_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode()


def totp_uri(secret, user, issuer="macenc"):
    label = urllib.parse.quote(f"{issuer}:{user}")
    return f"otpauth://totp/{label}?secret={secret}&issuer={urllib.parse.quote(issuer)}&algorithm=SHA1&digits=6&period=30"


def _hotp(secret, counter):
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    mac = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = mac[-1] & 15
    return f"{(struct.unpack('>I', mac[offset:offset + 4])[0] & 0x7FFFFFFF) % 1000000:06d}"


def totp_check(secret, code, last_step=0, now=None):
    """Returns the time step that matched (to block reuse of the same code), or 0."""
    code = "".join(char for char in str(code or "") if char.isdigit())
    if len(code) != 6:
        return 0
    step = int((now or time.time()) // 30)
    for candidate_step in (step, step - 1, step + 1):          # allow 30 s of clock drift
        if candidate_step > last_step and hmac.compare_digest(_hotp(secret, candidate_step), code):
            return candidate_step
    return 0


def recovery_codes(n=10):
    codes = ["-".join(secrets.token_hex(2) for _ in range(3)) for _ in range(n)]     # e.g. 3f9a-0c1e-77d2
    return codes, [hashlib.sha256(code.encode()).hexdigest() for code in codes]


def recovery_match(code, hashes):
    code_hash = hashlib.sha256("".join(str(code or "").lower().split()).encode()).hexdigest()
    return next((stored_hash for stored_hash in hashes if hmac.compare_digest(stored_hash, code_hash)), None)


# ------------------------------------------------------------- QR code ---
# Byte mode, error correction level M, versions 1-10 (up to 213 bytes: plenty for an otpauth link).
_EC = {1: (10, [(1, 16)]), 2: (16, [(1, 28)]), 3: (26, [(1, 44)]), 4: (18, [(2, 32)]), 5: (24, [(2, 43)]),
       6: (16, [(4, 27)]), 7: (18, [(4, 31)]), 8: (22, [(2, 38), (2, 39)]), 9: (22, [(3, 36), (2, 37)]),
       10: (26, [(4, 43), (1, 44)])}
_ALIGN = {1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34], 7: [6, 22, 38], 8: [6, 24, 42],
          9: [6, 26, 46], 10: [6, 28, 50]}
_EXP, _LOG = [0] * 512, [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _gmul(a, b):
    return 0 if a == 0 or b == 0 else _EXP[_LOG[a] + _LOG[b]]


def _rs(data, n):
    gen = [1]
    for i in range(n):                         # (x - a^0)(x - a^1)...(x - a^(n-1))
        gen = [a ^ _gmul(b, _EXP[i]) for a, b in zip(gen + [0], [0] + gen)]
    rem = [0] * n
    for d in data:
        f = d ^ rem[0]
        rem = rem[1:] + [0]
        for j in range(n):
            rem[j] ^= _gmul(gen[j + 1], f)
    return rem


def qr_matrix(text):
    data = text.encode()
    for ver in range(1, 11):
        ecn, groups = _EC[ver]
        cap = sum(c * k for c, k in groups)
        if 4 + (8 if ver < 10 else 16) + 8 * len(data) <= cap * 8:
            break
    else:
        raise ValueError("Text too long for the QR code.")
    bits = [0, 1, 0, 0] + [int(b) for b in format(len(data), "08b" if ver < 10 else "016b")]
    for byte in data:
        bits += [int(b) for b in format(byte, "08b")]
    bits += [0] * min(4, cap * 8 - len(bits))
    bits += [0] * (-len(bits) % 8)
    words = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    for i in range(cap - len(words)):
        words.append((0xEC, 0x11)[i % 2])
    blocks, k = [], 0
    for count, size in groups:
        for _ in range(count):
            blocks.append(words[k:k + size])
            k += size
    ecs = [_rs(b, ecn) for b in blocks]
    final = []
    for i in range(max(len(b) for b in blocks)):
        final += [b[i] for b in blocks if i < len(b)]
    for i in range(ecn):
        final += [e[i] for e in ecs]

    n = 17 + 4 * ver
    m = [[0] * n for _ in range(n)]
    fn = [[False] * n for _ in range(n)]

    def put(x, y, dark):
        m[y][x], fn[y][x] = int(dark), True

    for i in range(n):                         # timing patterns
        put(6, i, i % 2 == 0)
        put(i, 6, i % 2 == 0)
    for cx, cy in ((3, 3), (n - 4, 3), (3, n - 4)):   # finder patterns + separators
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                x, y = cx + dx, cy + dy
                if 0 <= x < n and 0 <= y < n:
                    d = max(abs(dx), abs(dy))
                    put(x, y, d not in (2, 4))
    al = _ALIGN[ver]
    for i, ay in enumerate(al):
        for j, ax in enumerate(al):
            if (i == 0 and j == 0) or (i == 0 and j == len(al) - 1) or (i == len(al) - 1 and j == 0):
                continue
            for dy in range(-2, 3):
                for dx in range(-2, 3):
                    put(ax + dx, ay + dy, max(abs(dx), abs(dy)) != 1)

    def format_bits(mask):
        d = (0 << 3) | mask                    # level M = 00
        r = d
        for _ in range(10):
            r = (r << 1) ^ ((r >> 9) * 0x537)
        b = ((d << 10) | r) ^ 0x5412
        for i in range(6):
            put(8, i, (b >> i) & 1)
        put(8, 7, (b >> 6) & 1)
        put(8, 8, (b >> 7) & 1)
        put(7, 8, (b >> 8) & 1)
        for i in range(9, 15):
            put(14 - i, 8, (b >> i) & 1)
        for i in range(8):
            put(n - 1 - i, 8, (b >> i) & 1)
        for i in range(8, 15):
            put(8, n - 15 + i, (b >> i) & 1)
        put(8, n - 8, 1)                       # always-dark module

    format_bits(0)                             # reserve the format areas
    if ver >= 7:
        r = ver
        for _ in range(12):
            r = (r << 1) ^ ((r >> 11) * 0x1F25)
        b = (ver << 12) | r
        for i in range(18):
            bit, a, c = (b >> i) & 1, n - 11 + i % 3, i // 3
            put(a, c, bit)
            put(c, a, bit)

    i = 0
    right = n - 1
    while right >= 1:                          # zig-zag data placement
        if right == 6:
            right = 5
        for vert in range(n):
            for j in range(2):
                x = right - j
                y = n - 1 - vert if ((right + 1) & 2) == 0 else vert
                if not fn[y][x] and i < len(final) * 8:
                    m[y][x] = (final[i >> 3] >> (7 - (i & 7))) & 1
                    i += 1
        right -= 2

    masks = [lambda x, y: (x + y) % 2 == 0, lambda x, y: y % 2 == 0, lambda x, y: x % 3 == 0,
             lambda x, y: (x + y) % 3 == 0, lambda x, y: (x // 3 + y // 2) % 2 == 0,
             lambda x, y: x * y % 2 + x * y % 3 == 0, lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0,
             lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0]

    def apply(k):
        for y in range(n):
            for x in range(n):
                if not fn[y][x] and masks[k](x, y):
                    m[y][x] ^= 1

    def penalty():
        p = 0
        for grid in (m, [list(c) for c in zip(*m)]):
            for row in grid:
                run, prev = 0, None
                for v in row:
                    run = run + 1 if v == prev else 1
                    prev = v
                    if run == 5:
                        p += 3
                    elif run > 5:
                        p += 1
                s = "".join(map(str, row))
                p += 40 * (s.count("10111010000") + s.count("00001011101"))
        for y in range(n - 1):
            for x in range(n - 1):
                if m[y][x] == m[y][x + 1] == m[y + 1][x] == m[y + 1][x + 1]:
                    p += 3
        dark = sum(map(sum, m))
        p += abs(dark * 20 - n * n * 10) // (n * n) * 10
        return p

    best = None
    for k in range(8):
        apply(k)
        format_bits(k)
        score = penalty()
        if best is None or score < best[0]:
            best = (score, k)
        apply(k)                               # undo
    apply(best[1])
    format_bits(best[1])
    return m


def qr_svg(text, scale=5):
    m = qr_matrix(text)
    n, q = len(m), 4                           # 4-module quiet zone
    size = (n + 2 * q) * scale
    rects = "".join(f'<rect x="{(x + q) * scale}" y="{(y + q) * scale}" width="{scale}" height="{scale}"/>'
                    for y in range(n) for x in range(n) if m[y][x])
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 {size} {size}" '
            f'shape-rendering="crispEdges"><rect width="{size}" height="{size}" fill="#fff"/><g fill="#000">{rects}</g></svg>')


# ------------------------------------------------------------ CrowdSec ---
class CrowdSecBouncer:
    """Checks visitors against your CrowdSec's decisions (LAPI). Needs a bouncer key:
    `cscli bouncers add macenc`. Answers are cached for a minute; if CrowdSec is down, nobody is blocked."""

    def __init__(self):
        self.cache = {}
        self.lock = threading.Lock()

    def banned(self, ip, cfg):
        crowdsec = cfg["security"]["crowdsec"]
        if not crowdsec.get("enabled") or not crowdsec.get("api_key") or not ip:
            return False
        now = time.time()
        with self.lock:
            cached = self.cache.get(ip)
            if cached and cached[1] > now:
                return cached[0]
        result = False
        try:
            request = urllib.request.Request(f"{crowdsec['url'].rstrip('/')}/v1/decisions?ip={urllib.parse.quote(ip)}",
                                         headers={"X-Api-Key": crowdsec["api_key"], "User-Agent": "macenc-bouncer"})
            with urllib.request.urlopen(request, timeout=2) as response:
                decisions = json.loads(response.read() or b"null") or []
            result = any(decision.get("type") in ("ban", "captcha") for decision in decisions)
        except Exception:
            result = False
        with self.lock:
            if len(self.cache) > 10000:
                self.cache.clear()
            self.cache[ip] = (result, now + 60)
        return result

    def test(self, cfg):
        crowdsec = cfg["security"]["crowdsec"]
        request = urllib.request.Request(f"{crowdsec['url'].rstrip('/')}/v1/decisions?ip=127.0.0.1",
                                     headers={"X-Api-Key": crowdsec["api_key"], "User-Agent": "macenc-bouncer"})
        try:
            with urllib.request.urlopen(request, timeout=4) as response:
                response.read()
            return "CrowdSec answered: the bouncer key works."
        except urllib.error.HTTPError as e:
            raise ValueError("CrowdSec refused the key (403): run `cscli bouncers add macenc` and paste that key."
                             if e.code == 403 else f"CrowdSec answered {e.code}.")
        except Exception as e:
            raise ValueError(f"Can't reach CrowdSec at {crowdsec['url']}: {getattr(e, 'reason', e)}")


# ------------------------------------------------- protection templates ---
def lan_networks():
    """This PC's home-network ranges (e.g. 192.168.1.0/24), for the firewall examples."""
    import subprocess
    networks = []
    try:
        output = subprocess.run(["ip", "-o", "-4", "addr", "show", "scope", "global"], capture_output=True,
                             text=True, timeout=5).stdout
        for line in output.splitlines():
            fields = line.split()
            if len(fields) > 3 and not fields[1].startswith(("docker", "br-", "veth", "tailscale", "wg", "tun")):
                network = ipaddress.ip_interface(fields[3]).network
                if network.is_private:
                    networks.append(str(network))
    except Exception:
        pass
    return networks or ["192.168.1.0/24"]


def protection_files(cfg=None):
    """Ready-to-use files for CrowdSec, fail2ban and ufw, with this install's paths filled in."""
    cfg = cfg or core.load_config()
    app, port, lan_ranges = str(core.APP), cfg["web"]["port"], lan_networks()
    logs = str(LOGS)
    allow_lan = "\n".join(f"sudo ufw allow from {network} to any port {port} proto tcp comment 'macenc from home network'" for network in lan_ranges)
    return {
        "crowdsec": [
            ("/etc/crowdsec/acquis.d/macenc.yaml", "Tells CrowdSec which files to read.", f"""\
# macenc dashboard logs
filenames:
  - {logs}/access.log
labels:
  type: nginx          # same format as nginx, so CrowdSec's web-attack scenarios work on it
---
filenames:
  - {logs}/auth.log
labels:
  type: macenc
"""),
            ("/etc/crowdsec/parsers/s01-parse/macenc-auth.yaml", "Understands macenc's login lines.", """\
name: macenc/macenc-auth
description: "macenc dashboard login events"
filter: "evt.Parsed.program == 'macenc'"
onsuccess: next_stage
grok:
  pattern: '%{TIMESTAMP_ISO8601:timestamp} macenc auth=%{NOTSPACE:auth_event} ip=%{IP:source_ip} user="%{DATA:user}"( reason=%{NOTSPACE:reason})?'
  apply_on: message
statics:
  - meta: log_type
    value: macenc_auth
  - meta: service
    value: macenc
  - meta: source_ip
    expression: evt.Parsed.source_ip
  - meta: auth_event
    expression: evt.Parsed.auth_event
  - meta: username
    expression: evt.Parsed.user
  - target: evt.StrTime
    expression: evt.Parsed.timestamp
"""),
            ("/etc/crowdsec/scenarios/macenc-bf.yaml", "Bans an address after 5 failed logins.", """\
type: leaky
name: macenc/macenc-bf
description: "macenc dashboard: repeated failed logins"
filter: "evt.Meta.log_type == 'macenc_auth' && evt.Meta.auth_event in ['failure', 'blocked']"
groupby: evt.Meta.source_ip
capacity: 4          # the 5th failure...
leakspeed: 2m        # ...within about 10 minutes triggers a ban
blackhole: 5m
labels:
  service: macenc
  type: bruteforce
  remediation: true
"""),
        ],
        "crowdsec_commands": f"""\
# 1. Install CrowdSec (Ubuntu/Debian) - or run it in Docker, mounting {logs} read-only
curl -s https://install.crowdsec.net | sudo sh
sudo apt install crowdsec
# 2. Web-attack scenarios for the access log (scanners, path traversal, sensitive files, bad bots)
sudo cscli collections install crowdsecurity/nginx crowdsecurity/base-http-scenarios crowdsecurity/http-cve
# 3. Save the three files above, then
sudo systemctl reload crowdsec
sudo cscli metrics          # macenc's files should show lines read and parsed
# 4. A bouncer key so macenc can block banned visitors itself (this also works through a Cloudflare tunnel)
sudo cscli bouncers add macenc       # paste the key in macenc: Settings -> Security -> CrowdSec
# 5. Optional: block banned addresses for the whole PC (does NOT see visitors coming through a tunnel)
sudo apt install crowdsec-firewall-bouncer-iptables
# Check it: sudo cscli decisions list   ·   unban: sudo cscli decisions delete --ip 1.2.3.4
""",
        "fail2ban": [
            ("/etc/fail2ban/filter.d/macenc.conf", "Finds failed logins in macenc's auth log.", """\
[Definition]
failregex = ^\\S+ macenc auth=(?:failure|blocked) ip=<HOST>
ignoreregex =
datepattern = ^%%Y-%%m-%%dT%%H:%%M:%%S%%z
"""),
            ("/etc/fail2ban/jail.d/macenc.local", "Bans for an hour after 5 failures in 10 minutes; also bans scanners hunting for admin pages.", f"""\
[macenc]
enabled  = true
filter   = macenc
logpath  = {logs}/auth.log
port     = {port}
maxretry = 5
findtime = 10m
bantime  = 1h

[macenc-botsearch]
enabled  = true
filter   = nginx-botsearch
logpath  = {logs}/access.log
port     = {port}
maxretry = 10
findtime = 10m
bantime  = 1d
"""),
        ],
        "fail2ban_commands": f"""\
sudo apt install fail2ban
# save the two files above, then
sudo systemctl restart fail2ban
sudo fail2ban-client status macenc
# test the filter against the log:
sudo fail2ban-regex {logs}/auth.log /etc/fail2ban/filter.d/macenc.conf
# unban: sudo fail2ban-client set macenc unbanip 1.2.3.4
""",
        "ufw_commands": f"""\
# First list what this PC serves, so nothing you use gets locked out (Plex, SSH, Radarr...):
sudo ss -ltnp
# Allow SSH before turning the firewall on, or you can lock yourself out of a remote PC:
sudo ufw allow from {lan_ranges[0]} to any port 22 proto tcp comment 'SSH from home network'
# The dashboard: only from your home network...
{allow_lan}
# ...and from Docker containers such as a Cloudflare tunnel (cloudflared) if you use one:
sudo ufw allow from 172.16.0.0/12 to any port {port} proto tcp comment 'macenc from Docker'
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw enable
sudo ufw status numbered
""",
        "lan": lan_ranges, "port": port, "logs": logs, "app": app,
    }


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 2 and sys.argv[1] == "export":       # write the protection files into a folder
        out = core.Path(sys.argv[2])
        f = protection_files()
        for kind in ("crowdsec", "fail2ban"):
            for dest, _, text in f[kind]:
                p = out / kind / dest.lstrip("/")
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(text)
                print(p)
    else:
        print(qr_svg(sys.argv[1] if len(sys.argv) > 1 else "hello"))
