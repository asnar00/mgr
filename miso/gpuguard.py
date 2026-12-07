#!/usr/bin/python3
"""gpuguard: kill WebKit processes that are keeping a hung GPU busy.

Runs as launchd agent org.mgr.gpuguard and checks every 2 s. Standard library
only, and it never talks to iTerm2, because the time it's needed is when iTerm2
or WindowServer has died or hung.

It acts in two cases:

1. Orphans. A WebKit GPU or WebContent process whose responsible app (iTerm2,
   Safari, Playwright...) is no longer running, or any Chromium helper of the
   native miso app (miso.app, Tauri/CEF: "miso Helper", "miso Helper (Renderer)",
   "miso Helper (GPU)"...) whose miso app has died. On 2026-12-06, WindowServer
   crashed during a GPU reset loop and took iTerm2 with it, but ftr's page kept
   rendering WebGPU (53 lights at 60 fps) in its orphaned WebContent process for
   47 more minutes, until the power button was held. An orphan has no window,
   so it is killed once it has been seen orphaned on two checks in a row.

2. A reset loop. RESETS GPU "progress timeout" resets (gpuEvent reports, or
   the driver's recoveryCount going up, whichever counts more) within WINDOW seconds
   (a loop resets about every 5 s). miso's tainted-GPU rule already holds every
   GPU-heavy page after the first reset; if the resets keep coming, that wasn't
   enough, so every WebKit GPU and WebContent process belonging to iTerm2 is
   killed, and the native miso app's renderer and GPU helpers (its pages and
   their GPU process; CEF restarts the GPU process, and the pages show as
   crashed). The pages then need reloading (`miso`, `show`, or the app's
   reload), which beats a frozen Mac. Then nothing happens for COOLDOWN seconds.

  gpuguard.py            # run (what launchd does)
  gpuguard.py --check    # show what it would do now, and do nothing

Logs to miso/gpuguard.log.
"""

import ctypes
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOG = HERE / "gpuguard.log"
REPORT_DIRS = [Path("/Library/Logs/DiagnosticReports"), Path("/Library/Logs/DiagnosticReports/Retired")]
TARGETS = ("com.apple.WebKit.GPU", "com.apple.WebKit.WebContent")
# The native miso app's Chromium (CEF) helpers live in miso.app/Contents/Frameworks.
# Their names: "miso Helper (Renderer)", "miso Helper (GPU)", "miso Helper (Plugin)",
# "miso Helper (Alerts)" and plain "miso Helper", which runs the GPU process
# (--type=gpu-process) as well as utilities (network, storage).
MISO_HELPER = "miso Helper"
MISO_BUNDLE = "miso.app/"
POLL = 2
RESETS, WINDOW, COOLDOWN = 3, 60, 30

_libc = ctypes.CDLL(None)
_responsible = _libc.responsibility_get_pid_responsible_for_pid  # private but long-standing libsystem call
_responsible.restype, _responsible.argtypes = ctypes.c_int, [ctypes.c_int]


def log(*a):
    with LOG.open("a") as f:
        print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, file=f, flush=True)


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def command(pid):
    return subprocess.run(["/bin/ps", "-o", "comm=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()


def webkit_processes():
    """[(pid, kind, responsible pid, responsible command or None if it has died)]"""
    out = subprocess.run(["/bin/ps", "-axo", "pid=,ppid=,comm="], capture_output=True, text=True).stdout
    found = []
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) != 3:
            continue
        pid, ppid, comm = int(parts[0]), int(parts[1]), parts[2].strip()
        base = os.path.basename(comm)
        if base in TARGETS:
            r = _responsible(pid)
            if r <= 1 or r == pid:
                continue  # unknown owner: leave it alone
            found.append((pid, base.rsplit(".", 1)[1], r, command(r) if alive(r) else None))
        elif base.startswith(MISO_HELPER) and MISO_BUNDLE in comm:
            # A CEF helper's owner is its parent, the miso app (macOS's responsible
            # process is whatever launched miso, e.g. iTerm2 for a dev build run from
            # a terminal). Parent gone (reparented to launchd) or no longer miso: orphan.
            owner = command(ppid) if ppid > 1 and alive(ppid) else None
            if owner and MISO_BUNDLE not in owner:
                owner = None
            found.append((pid, miso_kind(pid, base), ppid, owner))
    return found


def miso_kind(pid, name):
    """"miso-GPU", "miso-Renderer" or "miso-<other>" for a miso.app helper."""
    m = re.search(r"\((\w+)\)$", name)
    if m:
        return f"miso-{m.group(1)}"
    args = subprocess.run(["/bin/ps", "-o", "args=", "-p", str(pid)], capture_output=True, text=True).stdout
    t = re.search(r"--type=([\w-]+)", args)
    t = t.group(1) if t else "helper"
    return "miso-GPU" if t == "gpu-process" else "miso-Renderer" if t == "renderer" else f"miso-{t}"


_seen_resets = {}  # path -> (mtime, is a progress timeout)
_recoveries = {"count": None, "times": []}  # the driver's recoveryCount, and when we saw it go up


def driver_recoveries(now):
    """Times the GPU driver's own recoveryCount went up (it also counts recoveries
    that leave no gpuEvent report, as on 2026-12-06)."""
    try:
        out = subprocess.run(["/usr/sbin/ioreg", "-r", "-d", "1", "-c", "IOAccelerator", "-w0"],
                             capture_output=True, text=True, timeout=10).stdout
        n = sum(int(x) for x in re.findall(r'"recoveryCount"=(\d+)', out))
    except Exception:
        return [t for t in _recoveries["times"] if now - t <= WINDOW]
    if _recoveries["count"] is not None and n > _recoveries["count"]:
        _recoveries["times"] += [now] * (n - _recoveries["count"])
        log(f"GPU driver recovery: recoveryCount {_recoveries['count']} -> {n}")
    _recoveries["count"] = n
    _recoveries["times"] = [t for t in _recoveries["times"] if now - t <= WINDOW]
    return list(_recoveries["times"])


def recent_resets(now):
    """Times of GPU progress-timeout resets in the last WINDOW seconds."""
    times = []
    for d in REPORT_DIRS:
        for f in d.glob("gpuEvent-*.ips"):
            try:
                t = f.stat().st_mtime
            except OSError:
                continue
            if now - t > WINDOW:
                continue
            if str(f) not in _seen_resets:
                try:
                    _seen_resets[str(f)] = (t, "progress timeout" in f.read_text(errors="replace")[:20000])
                except OSError:
                    continue
            if _seen_resets[str(f)][1]:
                times.append(t)
    return sorted(times)


def kill(procs, why, dry):
    for pid, kind, r, owner in procs:
        what = f"{kind} {pid} (owner {owner or f'{r}, gone'})"
        if dry:
            print(f"would kill {what}: {why}")
            continue
        try:
            os.kill(pid, signal.SIGKILL)
            log(f"killed {what}: {why}")
        except ProcessLookupError:
            pass
        except Exception as e:
            log(f"could not kill {what}: {e}")


def check(state, dry=False):
    now = time.time()
    procs = webkit_processes()
    orphans = [p for p in procs if p[3] is None]
    if dry:
        for pid, kind, r, owner in procs:
            print(f"{kind} {pid}: owner {owner or f'{r} (gone)'}")
    # orphans: kill those also orphaned on the previous check
    due = [p for p in orphans if p[0] in state["orphans"]]
    if due:
        kill(due, "its app has died", dry)
    state["orphans"] = {p[0] for p in orphans} - {p[0] for p in due}
    # reset loop
    # gpuEvent reports and driver recoveries are often the same event: take whichever counts more
    reports, recoveries = recent_resets(now), driver_recoveries(now)
    resets = reports if len(reports) >= len(recoveries) else recoveries
    if dry:
        print(f"{len(resets)} GPU reset(s) in the last {WINDOW} s (acts at {RESETS})")
    if len(resets) >= RESETS and now - state["acted"] > COOLDOWN:
        iterm = [p for p in procs if p[3] and "iTerm" in p[3]]
        miso = [p for p in procs if p[1] in ("miso-GPU", "miso-Renderer")]
        why = f"{len(resets)} GPU resets in {now - resets[0]:.0f} s"
        if not dry:
            log(f"RESET LOOP: {why}; killing iTerm2's {len(iterm)} WebKit processes"
                f" and miso's {len(miso)} renderer and GPU helpers")
            state["acted"] = now
        kill(iterm + miso, why, dry)


def main():
    state = {"orphans": set(), "acted": 0.0}
    if "--check" in sys.argv:
        check(state, dry=True)
        return
    log("gpuguard running")
    while True:
        try:
            check(state)
        except Exception as e:
            log(f"error: {e!r}")
        time.sleep(POLL)


if __name__ == "__main__":
    main()
