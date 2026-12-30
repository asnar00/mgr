#!/usr/bin/env python3
"""memguard: on the mini, huddle and the listeners come before everything else (Ash, 2026-12-28).

"We should aggressively protect the huddles / listeners from going down, making them higher priority than anything
else on that machine." On 25 Dec 2026 the mini ran short of memory, Claude Code stopped huddle-ash's listeners, and
huddle-ash was deaf for three days. macOS gives no way to raise a user process's claim on memory, so the guard works
from the other end: when memory is short it ends the work that can be run again, before macOS or Claude Code ends
something that can't be missed.

Runs on the mini (launchd org.mgr.memguard, KeepAlive), standard library only. Every 10 s it reads free memory and
swap. Tight means under FREE_MIN % free, or swap over SWAP_MAX of what's allotted. After two tight readings in a row
it ends, biggest first, every process on the EXPENDABLE list: headless test browsers and the scripts that started
them. If it is still tight a minute later it ends the second list too (local model runners). It never touches
anything else: the sites, huddle's server and bridge, the tunnel, the doorman, postgres, agents' sessions and their
listeners are not on any list. Each action is one JSON line in ~/memguard/actions.log (time, memory, what was ended
and its folder); the laptop's watcher (alert/watch.py) reads the newest line and tells the forum, so the owner knows
to run it again later. ~/memguard/memguard.log has a line a minute.

  memguard.py            run (launchd does)
  memguard.py --check    print the memory, whether it's tight, and what it would end right now; changes nothing
"""
import glob
import json
import os
import re
import signal
import subprocess
import sys
import time

HOME = os.path.expanduser("~")
DIR = os.path.join(HOME, "memguard")
FREE_MIN = 12      # % free, from memory_pressure
SWAP_MAX = 0.90    # of the swap macOS has allotted
EVERY = 10
# Work that can be run again. First list: headless test browsers and whatever started them.
EXPENDABLE = [r"chrome-headless-shell", r"Google Chrome for Testing", r"ms-playwright/", r"--headless(=new)?\b"]
# Second list, only if still tight a minute after the first: local model runners (they load again on demand).
EXPENDABLE_2 = [r"ollama runner", r"llama-server"]
# Never ended, whatever a list says (belt and braces: none of these should match a list anyway).
PROTECTED = [r"huddle/", r"cloudflared", r"doorman", r"postgres", r"sshd", r"/claude\b", r"\bclaude ", r"listen", r"/wait",
             r"waker", r"memguard", r"unseen/", r"WhatsApp", r"dtach", r"launchd"]


def sh(cmd, t=15):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=t).stdout
    except Exception:
        return ""


def memory():
    free = re.search(r"free percentage:\s*(\d+)%", sh(["memory_pressure"]))
    sw = re.search(r"total = ([\d.]+)M\s+used = ([\d.]+)M", sh(["sysctl", "-n", "vm.swapusage"]))
    m = {"free_pct": int(free.group(1)) if free else None}
    if sw:
        m["swap_used_mb"], m["swap_total_mb"] = round(float(sw.group(2))), round(float(sw.group(1)))
    return m


def tight(m):
    if m.get("free_pct") is not None and m["free_pct"] < FREE_MIN:
        return True
    return bool(m.get("swap_total_mb")) and m["swap_used_mb"] / m["swap_total_mb"] > SWAP_MAX


def procs():
    out = []
    me = os.getuid()
    for line in sh(["ps", "-axo", "pid=,ppid=,uid=,rss=,command="]).splitlines():
        p = line.split(None, 4)
        if len(p) == 5 and p[2].isdigit() and int(p[2]) == me:
            out.append({"pid": int(p[0]), "ppid": int(p[1]), "mb": int(p[3]) // 1024, "cmd": p[4]})
    return out


def staying():
    """Browsers the test-browser registry marks "stays" (a service, e.g. esc's panels): never ended here either."""
    out = set()
    for f in glob.glob(os.path.join(HOME, ".miso", "test-browsers", "*.json")):
        try:
            e = json.load(open(f))
            if isinstance(e, dict) and e.get("stays"):
                out.add(int(e["pid"]))
        except Exception:
            pass
    return out


def targets(patterns):
    """Processes matching a list, plus the script that started them (a node or python parent that isn't protected),
    biggest first. Nothing protected, ever."""
    ps = procs()
    by = {p["pid"]: p for p in ps}
    stay = staying()
    safe = lambda p: p["pid"] not in stay and p["ppid"] not in stay and not any(re.search(x, p["cmd"]) for x in PROTECTED)
    hit = {p["pid"]: p for p in ps if any(re.search(x, p["cmd"]) for x in patterns) and safe(p)}
    for p in list(hit.values()):   # the starter: walk up while the parent is a script runner of ours
        par = by.get(p["ppid"])
        while par and par["pid"] not in hit and safe(par) and re.search(r"(^|/)(node|python3?|deno|bun)( |$)", par["cmd"]):
            hit[par["pid"]] = par
            par = by.get(par["ppid"])
    return sorted(hit.values(), key=lambda p: -p["mb"])


def cwd(pid):
    m = re.search(r"^n(.*)$", sh(["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"]), re.M)
    return m.group(1) if m else ""


def end(ts):
    for p in ts:
        p["cwd"] = cwd(p["pid"])
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for p in ts:
            try:
                os.kill(p["pid"], sig)
            except OSError:
                pass
        time.sleep(4)


def log(name, text):
    os.makedirs(DIR, exist_ok=True)
    p = os.path.join(DIR, name)
    try:   # keep the logs small: the mini's disk filled once already (24 Dec 2026)
        if os.path.getsize(p) > 2_000_000:
            os.replace(p, p + ".1")
    except OSError:
        pass
    with open(p, "a") as f:
        f.write(text + "\n")


def act(m, level):
    ts = targets(EXPENDABLE + (EXPENDABLE_2 if level > 1 else []))
    if not ts:
        return 0
    end(ts)
    after = memory()
    log("actions.log", json.dumps({"at": time.strftime("%Y-%m-%d %H:%M:%S"), "epoch": int(time.time()), "level": level,
                                   "before": m, "after": after, "freed_mb": sum(p["mb"] for p in ts),
                                   "ended": [{"pid": p["pid"], "mb": p["mb"], "cmd": p["cmd"][:160], "cwd": p["cwd"]} for p in ts]}))
    return len(ts)


def main():
    if "--check" in sys.argv:
        m = memory()
        print(json.dumps(m), "TIGHT" if tight(m) else "ok")
        for lvl, pats in ((1, EXPENDABLE), (2, EXPENDABLE + EXPENDABLE_2)):
            print(f"would end, level {lvl}:")
            for p in targets(pats):
                print(f"  {p['mb']:5d} MB  {p['pid']}  {p['cmd'][:110]}")
        return
    n = 0; acted = 0; tick = 0
    log("memguard.log", time.strftime("%Y-%m-%d %H:%M:%S") + " memguard started")
    while True:
        m = memory()
        t = tight(m)
        n = n + 1 if t else 0
        now = time.time()
        if n >= 2:
            level = 2 if acted and now - acted >= 60 else 1
            if not acted or now - acted >= 60:
                k = act(m, level)
                acted = now
                log("memguard.log", time.strftime("%Y-%m-%d %H:%M:%S") + f" tight {json.dumps(m)}: ended {k} (level {level})")
        if not t and acted and now - acted > 300:
            acted = 0
        tick += 1
        if tick % 6 == 0:
            log("memguard.log", time.strftime("%Y-%m-%d %H:%M:%S") + f" {json.dumps(m)}" + (" tight" if t else ""))
        time.sleep(EVERY)


if __name__ == "__main__":
    main()
