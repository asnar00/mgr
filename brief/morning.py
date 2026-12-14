#!/usr/bin/env python3
"""brief/morning.py: start the morning brief (launchd org.mgr.brief, Mon-Fri 07:45, log
brief/morning.log). Runs gather.py, waits (up to 3 h) until mgr's agent is idle in miso,
then types the prompt into mgr's terminal through misod (pty_write), so mgr's agent writes
brief/YYYY-MM-DD.md as brief/README.md says and puts up the ? for Ash.

  morning.py           as launchd runs it
  morning.py --now     don't wait for idle (still checks once)
Standard library only.
"""
import base64
import json
import os
import socket
import struct
import subprocess
import sys
import time
from datetime import date, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE = Path(os.environ.get("MISO_HOME") or Path.home() / ".miso") / "state.json"
PORT = int(os.environ.get("MISO_PORT") or 8720)
PROJECT = "mgr"


def log(msg):
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}", flush=True)


def mgr_status():
    try:
        for p in json.loads(STATE.read_text()).get("projects", []):
            if p["name"] == PROJECT:
                return p.get("status")
    except (OSError, ValueError):
        pass
    return None


def ws_send(msg):
    """One message to misod's /ws (a masked text frame)."""
    s = socket.create_connection(("127.0.0.1", PORT), timeout=5)
    key = base64.b64encode(os.urandom(16)).decode()
    s.send(f"GET /ws HTTP/1.1\r\nHost: 127.0.0.1:{PORT}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
           f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode())
    head = b""
    while b"\r\n\r\n" not in head:
        head += s.recv(1)
    if b" 101 " not in head.split(b"\r\n")[0]:
        raise RuntimeError(head.split(b"\r\n")[0].decode())
    p = json.dumps(msg).encode()
    n = len(p)
    hdr = bytes([0x81]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n))
    mask = os.urandom(4)
    s.send(hdr + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(p)))
    time.sleep(0.5)
    s.close()


def prompt():
    day = date.today()
    week = day.weekday() == 0
    return (f"[morning brief] It's {day:%A %d %B}: write {'this week' if week else 'today'}'s brief for Ash. "
            f"Follow ~/projects/mgr/brief/README.md: read brief/data.json (gathered just now), check anything "
            f"that looks stale, write brief/{day.isoformat()}.md, then put up the ? for Ash.")


def main():
    r = subprocess.run([sys.executable, str(HERE / "gather.py")], capture_output=True, text=True)
    log("gather: " + (r.stdout.strip() or r.stderr.strip()[-300:]))
    deadline = time.time() + (0 if "--now" in sys.argv else 3 * 3600)
    while True:
        st = mgr_status()
        if st in ("idle", "waiting", None) or time.time() >= deadline:
            break
        time.sleep(60)
    if st not in ("idle", "waiting"):
        log(f"mgr is {st}; typing the prompt anyway (it queues)")
    # text first, then Enter on its own, as a person types
    ws_send({"t": "pty_write", "project": PROJECT, "data": prompt()})
    time.sleep(1)
    ws_send({"t": "pty_write", "project": PROJECT, "data": "\r"})
    log("prompt typed into mgr")


if __name__ == "__main__":
    main()
