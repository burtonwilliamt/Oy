#!/usr/bin/env python3
"""An Oy node's own numbers for the admin page's Mesh card, on every node. Python's standard library only.
Unit: oy-node-stats.service (oy-deploy admin installs it on every node of the config).

Each minute, as the hub's user:
- its counts from its own local.db (read only), the last 24 hours per UTC hour: the round trips the apps report
  (rtt-<continent>-<bucket>, spec 4.1), requests served, server errors (5xx) and app error reports;
- its role, lag and when it last heard its leader (`oy status --json`), and its services' states (OY_NODE_UNITS:
  oy, and a learner's tunnel connector);
- its own health: the disk of its data and of / (a warning over 80 %), and its clock (a warning when not NTP-
  synchronized or more than 1 s off; timedatectl, or chronyc); a change of its warnings goes to its journal too;
- two probes: a request to the hub's public name through Cloudflare from here (OY_PROBE_URL, what a user near this
  node waits: Cloudflare hands it to a connector near its data centre; "warm" on a kept connection, "cold" with TCP
  and TLS; one request a minute, counted in "http" like any) and a TCP connect to each other member's mesh address
  (OY_NODE_PEERS; one round trip over the mesh's network: Murmur drops a connection without a TLS handshake silently).
It writes OUT_DIR/node.json (counts and milliseconds only, no account, address or device) and keeps the probes'
last 24 hours in STATE_DIRECTORY. With a socket from systemd (oy-node-stats.socket: this node's mesh address, port
8081, open to the admin's node only) it serves them read only: GET /node.json, GET /counts.json. counts.json: its
counters (COUNTERS) for the admin to add up over the mesh, each node counting what it took itself.

  oy_node_stats.py OUT_DIR          until stopped
  oy_node_stats.py --once OUT_DIR   one round, printed too, for a check by hand
"""

import http.client
import json
import os
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, urlsplit

OY = os.environ.get("OY_BIN", "/opt/yo/oy")
CONFIG = os.environ.get("OY_HUB_CONFIG", "/etc/oy/hub.toml")
DATA = os.environ.get("OY_DATA", "/var/lib/oy/murmur")
PROBE_URL = os.environ.get("OY_PROBE_URL", "")  # the service's public health URL (oy-deploy: [ingress] hostname); "" none
STATE = os.environ.get("STATE_DIRECTORY", ".")
REGIONS = ("eu", "am", "as", "other")
RTT_KINDS = tuple(f"rtt-{r}-{b}" for r in REGIONS for b in range(5))
COUNT_KINDS = ("http", "http-4xx", "http-5xx", "error", "yo-in", "yo-out", "media-in") + RTT_KINDS
# The hub's counters in local.db's `stat` (each node counts what it took itself: server/src/lib.rs Event::KINDS, the
# bots' media, the round trips, deliveries, the apps' reports): the admin adds them up over the mesh. Not the levels
# (active-*, queue-*, build:*, phones-*, open-*: an hour's sample of synced or held data, the same or a share on
# every node), never summed.
COUNTERS = ("yo-in", "yo-out", "media-in", "media-out", "group-create", "yo-in-bot", "media-in-bytes", "latency-1s",
            "latency-5s", "latency-60s", "latency-slow", "push-ok", "push-fail", "http", "http-4xx", "http-429",
            "http-5xx", "account-gone", "bot-yo", "bot-media", "push-folded", "push-paced", "crash", "error",
            "yo-out-bot", "latency-10m", "latency-1h", "latency-6h", "latency-24h", "deliveries")
COUNTER_SQL = ("key = '' AND (metric IN (" + ",".join("?" * len(COUNTERS)) + ") OR metric GLOB 'bot-media:*'"
               " OR metric GLOB 'rtt-*' OR metric GLOB 'diagnostics:*')")
HOURLY_DAYS = 7  # the counters by the hour for this many whole UTC days and today; older ones by the day
HOURS = 24
STEP = 10  # minutes per probe slot
SLOTS = 24 * 60 // STEP
_body = b"{}"
_counts_body = b"{}"
_body_lock = threading.Lock()


def peers(text: str) -> dict:
    """OY_NODE_PEERS "hub-4=100.70.185.21:7400 hub-5=..." -> {"hub-4": ("100.70.185.21", 7400)}."""
    out = {}
    for item in text.split():
        name, _, addr = item.partition("=")
        host, _, port = addr.rpartition(":")
        if name and host and port.isdigit():
            out[name] = (host, int(port))
    return out


def counts(now_ms: int, data: str = DATA) -> dict:
    """{kind: [24 hourly counts, the running hour last]} from local.db's hourly `stat` (the hub flushes each minute)."""
    hour = now_ms // 3_600_000
    db = sqlite3.connect("file:" + quote(os.path.join(data, "local.db")) + "?mode=ro", uri=True, timeout=5)
    try:
        rows = db.execute(f"SELECT metric, hour, sum(value) FROM stat WHERE key = '' AND hour > ? AND metric IN"
                          f" ({','.join('?' * len(COUNT_KINDS))}) GROUP BY 1, 2", (hour - HOURS, *COUNT_KINDS)).fetchall()
    finally:
        db.close()
    out = {}
    for kind, h, n in rows:
        out.setdefault(kind, [0] * HOURS)[h - hour + HOURS - 1] = n
    return out


def counter_rows(now_ms: int, data: str = DATA) -> dict:
    """This node's counters for the admin to add up (counts.json): by the hour since UTC midnight HOURLY_DAYS days
    ago ([metric, hour, value]), by the UTC day before that ([metric, day, value]), and by the minute for the last two
    hours ([kind, minute, n], the header's live strip)."""
    hour, minute = now_ms // 3_600_000, now_ms // 60_000
    cut = (hour // 24 - HOURLY_DAYS) * 24
    db = sqlite3.connect("file:" + quote(os.path.join(data, "local.db")) + "?mode=ro", uri=True, timeout=5)
    try:
        hours = db.execute(f"SELECT metric, hour, value FROM stat WHERE {COUNTER_SQL} AND hour >= ?", (*COUNTERS, cut)).fetchall()
        days = db.execute(f"SELECT metric, hour / 24, sum(value) FROM stat WHERE {COUNTER_SQL} AND hour < ? GROUP BY 1, 2",
                          (*COUNTERS, cut)).fetchall()
        minutes = db.execute("SELECT kind, minute, n FROM stat_minute WHERE minute > ?", (minute - 120,)).fetchall()
    finally:
        db.close()
    return {"hour": hour, "cut": cut, "hours": [list(r) for r in hours], "days": [list(r) for r in days],
            "minutes": [list(r) for r in minutes]}


def status() -> dict:
    run = subprocess.run([OY, "status", "--json", "--config", CONFIG], capture_output=True, text=True, timeout=15)
    if run.returncode:
        raise OSError(run.stderr.strip()[:200] or f"oy status: exit {run.returncode}")
    s = json.loads(run.stdout)
    return {k: s.get(k) for k in ("id", "zone", "role", "lag", "leader_heard_ms")}


_edge = {"conn": None}


def units(names: str) -> dict:
    """OY_NODE_UNITS "oy.service cloudflared-oy.service" -> {unit: {state, sub, since, restarts}} (systemctl show,
    no privileges needed): the admin's Status lists the mesh's services from these."""
    out = {}
    for name in names.split():
        try:
            text = subprocess.run(["systemctl", "show", name, "--timestamp=unix", "-p",
                                   "ActiveState,SubState,ActiveEnterTimestamp,NRestarts,LoadState"],
                                  capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.SubprocessError) as e:
            out[name] = {"state": None, "error": str(e)[:120]}
            continue
        d = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
        since = d.get("ActiveEnterTimestamp", "")
        out[name] = {"state": d.get("ActiveState") if d.get("LoadState") != "not-found" else "not-found",
                     "sub": d.get("SubState"), "since": int(since[1:]) if since.startswith("@") else None,
                     "restarts": int(d["NRestarts"]) if d.get("NRestarts", "").isdigit() else None}
    return out


def probe_edge(url: str = PROBE_URL) -> dict:
    """The public name through Cloudflare from here, in ms: "warm" a request on the connection kept from the minute
    before (what an app with an open connection waits), "cold" one on a new connection (TCP, TLS and the request),
    made only when there is none (Cloudflare closed it): one request a minute, two after a reconnect. And the
    Cloudflare data centre that answered (cf-ray's suffix)."""
    u = urlsplit(url)
    out = {}
    for _ in range(3):  # (a kept connection found gone,) a new one, the warm request on it
        cold = _edge["conn"] is None
        conn = _edge["conn"]
        try:
            if cold:
                # The name looked up before the clock starts, IPv4 first (a host without a working IPv6 route would
                # otherwise wait out a timeout per address first; curl's happy eyeballs, in short).
                port = u.port or 443
                addrs = sorted(socket.getaddrinfo(u.hostname, port, type=socket.SOCK_STREAM), key=lambda a: a[0] != socket.AF_INET)
                conn = _edge["conn"] = http.client.HTTPSConnection(u.hostname, port, timeout=10)
                conn._create_connection = lambda _addr, timeout, source=None: socket.create_connection(addrs[0][4][:2], timeout, source)
            t = time.monotonic()
            conn.request("GET", u.path or "/", headers={"User-Agent": "oy-node-stats", "Cache-Control": "no-cache"})
            r = conn.getresponse()
            r.read()
            ms = round((time.monotonic() - t) * 1000, 1)
        except (OSError, http.client.HTTPException) as e:
            conn.close()
            _edge["conn"] = None
            if cold:
                return {**out, "error": str(e)[:120] or type(e).__name__}
            continue  # the kept connection was gone: once more on a new one
        if r.status != 200 or r.getheader("connection", "").lower() == "close":
            conn.close()
            _edge["conn"] = None
        if r.status != 200:
            return {**out, "error": f"HTTP {r.status}"}
        out["colo"] = (r.getheader("cf-ray") or "").rpartition("-")[2] or None
        out["cold" if cold else "warm"] = ms
        if not cold or _edge["conn"] is None:
            return out
    return out


def probe_tcp(host: str, port: int, tries: int = 3) -> float | None:
    """The fastest of a few TCP connects (one round trip each) in ms, None when none got through."""
    best = None
    for _ in range(tries):
        t = time.monotonic()
        try:
            with socket.create_connection((host, port), timeout=3):
                ms = (time.monotonic() - t) * 1000
            best = ms if best is None else min(best, ms)
        except OSError:
            pass
    return None if best is None else round(best, 1)


DISK_WARN_PCT = 80
CLOCK_WARN_MS = 1000


def disk(paths=(DATA, "/")) -> list:
    """The filesystems of the hub's data and of /, once each: [{path, used_pct, free}] (df's use%: used over used and
    what an unprivileged writer may still use)."""
    out, seen = [], set()
    for path in paths:
        try:
            st, dev = os.statvfs(path), os.stat(path).st_dev
        except OSError as e:
            out.append({"path": path, "error": str(e)[:120]})
            continue
        if dev in seen:
            continue
        seen.add(dev)
        used, free = (st.f_blocks - st.f_bfree) * st.f_frsize, st.f_bavail * st.f_frsize
        out.append({"path": path, "used_pct": round(100 * used / (used + free), 1) if used + free else 0.0, "free": free})
    return out


def offset_ms(text: str) -> float | None:
    """`timedatectl timesync-status`'s "Offset: -1.234ms" ("+5min 3.1s": us, ms, s, min, h) in ms; None without one."""
    for line in text.splitlines():
        key, _, value = line.strip().partition(":")
        if key != "Offset":
            continue
        value = value.strip()
        sign, total = (-1 if value.startswith("-") else 1), 0.0
        for part in value.lstrip("+-").split():
            for unit, scale in (("us", 0.001), ("ms", 1.0), ("min", 60_000.0), ("s", 1000.0), ("h", 3_600_000.0)):
                if part.endswith(unit):
                    try:
                        total += float(part[:-len(unit)]) * scale
                    except ValueError:
                        return None
                    break
            else:
                return None
        return round(sign * total, 3)
    return None


def _run(args: list) -> str | None:
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def clock() -> dict:
    """Whether the system clock is NTP-synchronized (timedatectl) and its offset from the NTP server in ms:
    systemd-timesyncd's last one (`timedatectl timesync-status`), else chrony's (`chronyc -c tracking`: system
    time, seconds). None where neither says."""
    sync = _run(["timedatectl", "show", "-p", "NTPSynchronized", "--value"])
    out = {"synced": {"yes": True, "no": False}.get((sync or "").strip()), "offset_ms": None, "source": None}
    text = _run(["timedatectl", "timesync-status"])
    if text is not None and offset_ms(text) is not None:
        out.update(offset_ms=offset_ms(text), source="timesyncd")
        return out
    text = _run(["chronyc", "-c", "tracking"])
    fields = (text or "").strip().split(",")
    try:
        out.update(offset_ms=round(float(fields[4]) * 1000, 3), source="chrony")
    except (IndexError, ValueError):
        pass
    return out


def warnings(d: list, c: dict) -> list:
    """What this node finds wrong with itself: a disk over 80 %, a clock not NTP-synchronized or more than 1 s off
    (Murmur's leases and the hub's checks of signed times need it; soak F-I lost Yos to a 5-minute skew)."""
    out = [f"disk {x['path']} {x['used_pct']:g} % full" for x in d if (x.get("used_pct") or 0) > DISK_WARN_PCT]
    if c.get("synced") is False:
        out.append("clock not NTP-synchronized")
    if c.get("offset_ms") is not None and abs(c["offset_ms"]) > CLOCK_WARN_MS:
        out.append(f"clock {c['offset_ms'] / 1000:+.1f} s off")
    return out


_warned = {"last": []}


def health() -> dict:
    """{disk, clock, warnings}; a change of the warnings is logged too (the node's journal has it without the admin)."""
    d, c = disk(), clock()
    w = warnings(d, c)
    if w != _warned["last"]:
        print("oy-node-stats: " + ("; ".join(w) if w else "disk and clock ok again"), file=sys.stderr, flush=True)
        _warned["last"] = w
    return {"disk": d, "clock": c, "warnings": w}


class History:
    """The probes per minute for 24 hours: {minute: {"edge": ms|None, "cold": ms|None, "mesh": {peer: ms|None}}},
    kept in a small file so a restart does not empty the lines."""

    def __init__(self, path: str):
        self.path = path
        try:
            with open(path) as f:
                self.minutes = {int(k): v for k, v in json.load(f).items()}
        except (OSError, ValueError, AttributeError):
            self.minutes = {}

    def add(self, minute: int, sample: dict) -> None:
        self.minutes[minute] = sample
        for m in [m for m in self.minutes if m <= minute - SLOTS * STEP]:
            del self.minutes[m]
        try:
            tmp = self.path + ".new"
            with open(tmp, "w") as f:
                json.dump(self.minutes, f)
            os.replace(tmp, self.path)
        except OSError:
            pass

    def slots(self, end_min: int) -> dict:
        """Ten-minute slots ending with end_min's, oldest first: per series [average ms or None, failed probes]."""
        start = end_min - end_min % STEP - (SLOTS - 1) * STEP
        names = sorted({p for s in self.minutes.values() for p in (s.get("mesh") or {})})
        series = {"edge": [], "cold": [], **{f"mesh:{p}": [] for p in names}}
        for i in range(SLOTS):
            samples = [self.minutes[m] for m in range(start + i * STEP, start + (i + 1) * STEP) if m in self.minutes]
            for key, out in series.items():
                values = [s.get(key) if not key.startswith("mesh:") else (s.get("mesh") or {}).get(key[5:], "absent")
                          for s in samples]
                values = [v for v in values if v != "absent"]
                ok = [v for v in values if v is not None]
                out.append([round(sum(ok) / len(ok), 1) if ok else None, len(values) - len(ok)])
        return {"step": STEP, "start_min": start, "edge": series["edge"], "cold": series["cold"],
                "mesh": {p: series[f"mesh:{p}"] for p in names}}


def write_file(out_dir: str, name: str, body: bytes) -> None:
    tmp = os.path.join(out_dir, name + ".new")
    with open(tmp, "wb") as f:
        f.write(body)
    os.chmod(tmp, 0o644)  # counts only: the admin's users read it
    os.replace(tmp, os.path.join(out_dir, name))


def round_once(out_dir: str, history: History, members: dict) -> dict:
    now = int(time.time() * 1000)
    minute = now // 60000
    out = {"at_ms": now, "hour": now // 3_600_000, "errors": {}}
    try:
        out.update(status())
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        out["errors"]["status"] = str(e)[:200]
    try:
        out["counts"] = counts(now)
    except sqlite3.Error as e:
        out["errors"]["counts"] = str(e)[:200]
    out["units"] = units(os.environ.get("OY_NODE_UNITS", ""))
    out["health"] = health()
    edge = probe_edge() if PROBE_URL else {"error": "no OY_PROBE_URL"}
    mesh = {name: probe_tcp(host, port) for name, (host, port) in members.items() if name != out.get("id")}
    history.add(minute, {"edge": edge.get("warm"), "cold": edge.get("cold"), "mesh": mesh})
    out["probe"] = {"url": PROBE_URL, "last": {**edge, "mesh": mesh}, **history.slots(minute)}
    try:
        counted = {"id": out.get("id"), "at_ms": now, **counter_rows(now)}
    except sqlite3.Error as e:
        counted = {"id": out.get("id"), "at_ms": now, "error": str(e)[:200]}
    counts_body = json.dumps(counted, separators=(",", ":")).encode()
    write_file(out_dir, "counts.json", counts_body)
    body = json.dumps(out, separators=(",", ":")).encode()
    tmp = os.path.join(out_dir, "node.json.new")
    with open(tmp, "wb") as f:
        f.write(body)
    os.chmod(tmp, 0o644)  # counts and milliseconds only: the admin page's user reads it
    os.replace(tmp, os.path.join(out_dir, "node.json"))
    global _body, _counts_body
    with _body_lock:
        _body, _counts_body = body, counts_body
    return out


class Serve(BaseHTTPRequestHandler):
    """GET /node.json and /counts.json, nothing else. The socket admits the admin's node only (systemd's
    IPAddressAllow)."""
    server_version = "oy-node-stats"
    sys_version = ""

    def log_message(self, fmt, *args):
        pass

    def do_GET(self):
        if self.path == "/counts.json":
            with _body_lock:
                body = _counts_body
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path != "/node.json":
            self.send_error(404)
            return
        with _body_lock:
            body = _body
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


def serve_systemd_socket() -> None:
    """Serve on the socket systemd passed (LISTEN_FDS), if any."""
    if os.environ.get("LISTEN_PID") != str(os.getpid()) or os.environ.get("LISTEN_FDS") != "1":
        return
    sock = socket.socket(fileno=3)
    server = ThreadingHTTPServer(sock.getsockname()[:2], Serve, bind_and_activate=False)
    server.socket.close()
    server.socket = sock
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()


def main(argv: list) -> int:
    loop = not (argv and argv[0] == "--once")
    args = argv if loop else argv[1:]
    if len(args) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    out_dir = args[0]
    members = peers(os.environ.get("OY_NODE_PEERS", ""))
    history = History(os.path.join(STATE, "probes.json"))
    if not loop:
        print(json.dumps(round_once(out_dir, history, members), indent=1))
        return 0
    serve_systemd_socket()
    while True:
        started = time.time()
        try:
            round_once(out_dir, history, members)
        except Exception as e:  # noqa: BLE001 -- one bad round must not end the service
            print(f"oy-node-stats: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        time.sleep(max(1.0, 60 - (time.time() - started) % 60))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
