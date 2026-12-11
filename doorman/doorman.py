#!/usr/bin/env python3
"""doorman: wakes dormant sites on the mini when someone asks for them.

The Cloudflare tunnel points every dormant hostname at the doorman (one port).
For each request the doorman reads the Host header, logs the request, makes sure
that site's server is running (starting it if not), and then passes the
connection straight through, bytes both ways, so streaming, slow uploads and
websockets work unchanged. A site that doesn't answer within WAKE_WAIT seconds
gets a plain "waking up" page that reloads itself (or a 503 with Retry-After for
non-page requests), never a Cloudflare error. A site with no open connections
and no traffic for its idle time is stopped again.

Standard library only. Config: sites.json beside this file (or $DOORMAN_SITES):

  {"miso.example.org": {"port": 8095, "launchd": "com.noob.miso", "idle": 30},
   "fieldnote.example.org": {"port": 8083, "cmd": ["node", "server.js"],
                             "cwd": "~/site/fieldnote", "idle": 30},
   "always.example.org": {"port": 8100, "sleep": false}}

  port     where the site's own server listens (on 127.0.0.1)
  launchd  its LaunchAgent label: started with bootstrap/kickstart, stopped
           with bootout (the plist stays, so it loads again at the next boot
           and sleeps after its idle time)
  cmd/cwd  or a command to start it (its own session; output to logs/NAME.log),
           stopped with SIGTERM to whatever listens on the port
  idle     minutes without traffic before it is stopped (default 30)
  also     other LaunchAgent labels to stop with it (e.g. a second server on the
           same port, which would otherwise answer in its place)
  sleep    false: never stopped, only passed through (and woken if down)
  name     label for logs (default: the hostname's first part)
  none of launchd/cmd: can't be started; shows a "this site is asleep" page

Logs: requests.log (one line per request: time, host, method, path, client,
what happened) and doorman.log (starts, stops, errors), beside this file.
The sites file is re-read when it changes, so adding a site needs no restart.

  doorman.py [--port 8150]     run (what launchd starts)
  doorman.py --check           show each site and whether it's up
"""
import json
import os
import select
import signal
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
SITES = Path(os.environ.get("DOORMAN_SITES", HERE / "sites.json"))
LOGS = Path(os.environ.get("DOORMAN_LOGS", HERE))
WAKE_WAIT = 10.0    # seconds to hold a request while the site starts
HEAD_MAX = 65536
UID = os.getuid()

lock = threading.Lock()
sites = {}          # host -> config dict
sites_mtime = 0.0
state = {}          # name -> {"active": n, "last": t, "starting": Lock}


def log(msg):
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S}  {msg}\n"
    with open(LOGS / "doorman.log", "a") as f:
        f.write(line)


def log_request(host, method, path, client, what):
    with open(LOGS / "requests.log", "a") as f:
        f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}\t{host}\t{method}\t{path[:300]}\t{client}\t{what}\n")


def load_sites():
    global sites, sites_mtime
    try:
        m = SITES.stat().st_mtime
    except FileNotFoundError:
        return
    if m == sites_mtime:
        return
    try:
        raw = json.loads(SITES.read_text())
    except (OSError, ValueError) as e:
        log(f"sites file unreadable, keeping the old one: {e}")
        return
    new = {}
    for host, c in raw.items():
        c = dict(c)
        c.setdefault("name", host.split(".")[0])
        c.setdefault("idle", 30)
        c.setdefault("sleep", True)
        new[host.lower()] = c
        state.setdefault(c["name"], {"active": 0, "last": time.time(), "starting": threading.Lock()})
    with lock:
        sites, sites_mtime = new, m
    log(f"sites loaded: {len(new)} hostnames")


def port_up(port, timeout=0.5):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


def launchctl(*args):
    r = subprocess.run(["launchctl", *args], capture_output=True, text=True)
    return r.returncode, (r.stdout + r.stderr).strip()


def start(c):
    """Start a site's server (no waiting). Returns False if it can't be started."""
    if c.get("launchd"):
        label = c["launchd"]
        rc, _ = launchctl("print", f"gui/{UID}/{label}")
        if rc != 0:   # not loaded (we booted it out): load it, which runs it
            plist = Path.home() / "Library/LaunchAgents" / f"{label}.plist"
            rc, out = launchctl("bootstrap", f"gui/{UID}", str(plist))
        else:
            rc, out = launchctl("kickstart", f"gui/{UID}/{label}")
        log(f"start {c['name']} ({label}): rc {rc} {out}")
        return True
    if c.get("cmd"):
        cwd = os.path.expanduser(c.get("cwd", "~"))
        out = open(LOGS / f"logs/{c['name']}.log", "a")
        subprocess.Popen([os.path.expanduser(a) for a in c["cmd"]], cwd=cwd, stdout=out,
                         stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
        log(f"start {c['name']}: {' '.join(c['cmd'])} in {cwd}")
        return True
    return False


def stop(c):
    for label in c.get("also", []):   # other jobs on the same port, which would answer for it
        rc, out = launchctl("bootout", f"gui/{UID}/{label}")
        log(f"sleep {c['name']} (also {label}): rc {rc} {out}")
    if c.get("launchd"):
        rc, out = launchctl("bootout", f"gui/{UID}/{c['launchd']}")
        log(f"sleep {c['name']} ({c['launchd']}): rc {rc} {out}")
    else:
        r = subprocess.run(["lsof", "-tiTCP:%d" % c["port"], "-sTCP:LISTEN"], capture_output=True, text=True)
        pids = [int(p) for p in r.stdout.split()]
        for p in pids:
            try:
                os.kill(p, signal.SIGTERM)
            except ProcessLookupError:
                pass
        log(f"sleep {c['name']}: SIGTERM {pids}")


def ensure_up(c):
    """True once the site answers; False if it didn't within WAKE_WAIT."""
    if port_up(c["port"]):
        return True
    st = state[c["name"]]
    with st["starting"]:          # one start per site, however many requests
        if port_up(c["port"]):
            return True
        if not start(c):
            return False
        end = time.time() + WAKE_WAIT
        while time.time() < end:
            if port_up(c["port"]):
                log(f"awake {c['name']}")
                return True
            time.sleep(0.25)
    return port_up(c["port"])


PAGE = """<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">{refresh}
<title>{title}</title><style>body{{font:18px/1.5 -apple-system,system-ui,sans-serif;
display:flex;align-items:center;justify-content:center;height:90vh;margin:0;color:#333}}
p{{color:#777;font-size:15px}}</style></head><body><div><h1>{title}</h1><p>{text}</p></div></body></html>"""


def reply(conn, code, title, text, refresh=0):
    body = PAGE.format(title=title, text=text,
                       refresh=f'<meta http-equiv="refresh" content="{refresh}">' if refresh else "").encode()
    reason = {200: "OK", 404: "Not Found", 503: "Service Unavailable"}[code]
    head = (f"HTTP/1.1 {code} {reason}\r\nContent-Type: text/html; charset=utf-8\r\n"
            f"Content-Length: {len(body)}\r\nCache-Control: no-store\r\nConnection: close\r\n")
    if code == 503:
        head += "Retry-After: 5\r\n"
    conn.sendall(head.encode() + b"\r\n" + body)


def pipe(a, b, st):
    """Copy bytes both ways until either side closes."""
    socks = [a, b]
    try:
        while True:
            r, _, x = select.select(socks, [], socks, 60)
            if x:
                return
            if not r:
                continue        # idle but open: still counts as active
            for s in r:
                data = s.recv(65536)
                if not data:
                    return
                (b if s is a else a).sendall(data)
            st["last"] = time.time()
    except OSError:
        return


def handle(conn, addr):
    try:
        conn.settimeout(30)
        buf = b""
        while b"\r\n\r\n" not in buf and len(buf) < HEAD_MAX:
            chunk = conn.recv(65536)
            if not chunk:
                return
            buf += chunk
        head = buf.split(b"\r\n\r\n", 1)[0].decode("latin-1")
        lines = head.split("\r\n")
        parts = lines[0].split(" ")
        method, path = (parts + ["", ""])[:2]
        hdrs = {}
        for l in lines[1:]:
            k, _, v = l.partition(":")
            hdrs[k.strip().lower()] = v.strip()
        host = hdrs.get("host", "").split(":")[0].lower()
        client = hdrs.get("cf-connecting-ip") or addr[0]
        load_sites()
        c = sites.get(host)
        if not c:
            log_request(host, method, path, client, "unknown host")
            reply(conn, 404, "Not here", "This address isn't served here.")
            return
        st = state[c["name"]]
        st["last"] = time.time()
        if not ensure_up(c):
            can_start = bool(c.get("launchd") or c.get("cmd"))
            log_request(host, method, path, client, "waking" if can_start else "asleep, can't start")
            page = method == "GET" and "text/html" in hdrs.get("accept", "")
            if not can_start:
                reply(conn, 503, "Asleep", "This site is resting. Ask Ash if you need it.")
            elif page:
                reply(conn, 200, "Waking up…", "This site was asleep. It'll be ready in a few seconds.", refresh=3)
            else:
                reply(conn, 503, "Waking up…", "Try again in a few seconds.")
            return
        log_request(host, method, path, client, "pass")
        if "upgrade" not in hdrs.get("connection", "").lower():
            # One request per connection: cloudflared reuses connections, and every
            # dormant hostname shares this port, so a kept-alive connection could carry
            # a request for another site next. Closing after each answer keeps bytes
            # going only to the site the Host header named.
            rest = buf.split(b"\r\n\r\n", 1)[1]
            kept = [l for l in lines[1:] if l.split(":")[0].strip().lower() not in ("connection", "keep-alive")]
            buf = ("\r\n".join([lines[0], *kept, "Connection: close"]) + "\r\n\r\n").encode("latin-1") + rest
        back = socket.create_connection(("127.0.0.1", c["port"]), timeout=10)
        back.settimeout(None)
        conn.settimeout(None)
        back.sendall(buf)
        with lock:
            st["active"] += 1
        try:
            pipe(conn, back, st)
        finally:
            with lock:
                st["active"] -= 1
                st["last"] = time.time()
            back.close()
    except Exception as e:  # one bad connection must never take the doorman down
        log(f"error from {addr}: {e!r}")
    finally:
        try:
            conn.close()
        except OSError:
            pass


def reaper():
    while True:
        time.sleep(60)
        try:
            load_sites()
            done = set()
            for c in list(sites.values()):
                n = c["name"]
                if n in done or not c["sleep"] or not (c.get("launchd") or c.get("cmd")):
                    continue
                done.add(n)
                st = state[n]
                if st["active"] == 0 and time.time() - st["last"] > c["idle"] * 60 and port_up(c["port"]):
                    stop(c)
        except Exception as e:
            log(f"reaper error: {e!r}")


def check():
    load_sites()
    seen = set()
    for host, c in sorted(sites.items()):
        how = c.get("launchd") or (" ".join(c["cmd"]) if c.get("cmd") else "can't start")
        mode = f"sleeps after {c['idle']} min" if c["sleep"] else "always passed through"
        print(f"{host:32} {c['port']:>5}  {'UP  ' if port_up(c['port']) else 'down'}  {mode:24} {how}")


def main():
    if "--check" in sys.argv:
        return check()
    port = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 8150
    (LOGS / "logs").mkdir(parents=True, exist_ok=True)
    load_sites()
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", port))
    srv.listen(128)
    log(f"doorman up on 127.0.0.1:{port}, sites from {SITES}")
    threading.Thread(target=reaper, daemon=True).start()
    while True:
        conn, addr = srv.accept()
        threading.Thread(target=handle, args=(conn, addr), daemon=True).start()


if __name__ == "__main__":
    main()
