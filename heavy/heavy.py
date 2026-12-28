#!/usr/bin/env python3
"""heavy: one shared answer to "may I run heavy work on this laptop now?" (Ash, 2026-12-20:
computer time without asking him; the laptop is both workshop and instrument).

  heavy ok                 exit 0 "yes", or exit 1 "no: <why>". Changes nothing.
  heavy run [--why TEXT] [--timing] -- CMD [ARGS...]   (--timing: normal priority, for checks that measure time)
                           wait until the laptop is free, then run CMD at background priority, one heavy
                           job at a time across all agents (the others queue). If the laptop stops being
                           free mid-run (a set, a demo, the room going live), CMD's process group is paused
                           (SIGSTOP) and resumed (SIGCONT) when it's free again. Exits with CMD's status.
  heavy status             what's running, what's waiting, and whether the laptop is free.

"Not free" means any of:
  - show mode: ~/.miso/show-mode exists (show-mode on, around a set);
  - a demo hold: `demo-hold status` exits 0 (demo-hold on [min] [why]; it always ends by itself);
  - Frankie or the room is playing: http://127.0.0.1:5181/pad/status has ftr.connected true, unless its hud is
    fresh and says the transport is stopped (connected but stopped counts as free, 2026-12-28).
Heavy work is anything that takes many cores or the GPU for more than a few seconds: builds, whole test
runs, analysis (demucs, SAM, Flamingo, separators), headless GPU tests, model downloads that fill the disk.
Agents use this instead of asking Ash for a go to "borrow the GPU" or "run it while Frankie isn't playing".
State: ~/.heavy/ (lock, queue). Log: ~/.heavy/log.
"""
import json, os, signal, subprocess, sys, time, urllib.request

HOME = os.path.expanduser("~")
D = os.path.join(HOME, ".heavy")
LOCK = os.path.join(D, "lock")      # a folder: made atomically; holds info.json
QUEUE = os.path.join(D, "queue")    # one file per waiter: <time>-<pid>.json
LOG = os.path.join(D, "log")
POLL = 5


def log(msg):
    os.makedirs(D, exist_ok=True)
    with open(LOG, "a") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")


def why_not():
    """None if the laptop is free for heavy work, else the reason."""
    if os.path.exists(os.path.join(HOME, ".miso", "show-mode")):
        return "show mode"
    mode = "rehearsal"   # Ash's system-wide mode (mode/mode.py, 2026-12-28); no file means rehearsal
    try:
        mode = json.load(open(os.path.join(HOME, ".miso", "mode"))).get("mode", mode)
    except Exception:
        pass
    if mode == "show":
        return "show mode"
    dh = os.path.join(HOME, ".local", "bin", "demo-hold")
    if os.path.exists(dh):
        try:
            r = subprocess.run([dh, "status"], capture_output=True, text=True, timeout=10)
            if r.returncode == 0:
                return "demo hold: " + r.stdout.strip()
        except Exception:
            pass
    try:
        with urllib.request.urlopen("http://127.0.0.1:5181/pad/status", timeout=3) as r:
            st = json.load(r)
            if mode != "dev" and (st.get("ftr") or {}).get("connected"):   # dev mode: heavy jobs run even while he plays
                # Connected isn't playing: Ash's show tab keeps Frankie connected all day (fusion-ash, forum #953).
                # Free only when the page itself says, freshly, that the transport is stopped; a job pauses when it starts.
                hud = st.get("hud") or {}
                # (transport is null after a reload, before he has first played: fusion-ash, forum #959)
                stopped = hud.get("following") == "stopped" and (hud.get("transport") or {}).get("playing") is not True
                if not stopped or st.get("hudStale") or (st.get("hudAge") or 1e9) > 5000:
                    return "Frankie / the room is playing, or its state isn't known (ftr.connected)"
    except Exception:
        pass
    return None


def started(pid):
    """The process's start time as ps gives it, or "" if there's no such process. Stored with each
    entry so a pid macOS has given to another process can't hold the queue (2026-12-21: an orphan's
    pid, reused by misod, held it overnight; esc-porter found it, forum #816)."""
    try:
        return subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True,
                              text=True, timeout=5).stdout.strip()
    except Exception:
        return ""


def alive(pid, start=None):
    if not isinstance(pid, int) or pid <= 0:
        return False  # kill(0) would signal our own group and look alive
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    if start:  # entries written before 2026-12-21 have none: pid alone, as before
        return started(pid) == start
    return True


def holder():
    try:
        info = json.load(open(os.path.join(LOCK, "info.json")))
    except Exception:
        return None
    return info if alive(info.get("pid", 0), info.get("start")) else None


def take_lock(info):
    os.makedirs(D, exist_ok=True)
    try:
        os.mkdir(LOCK)
    except FileExistsError:
        if holder() is not None:
            return False
        # a dead holder: take its lock over (overwrite, never delete by variable)
    with open(os.path.join(LOCK, "info.json"), "w") as f:
        json.dump(info, f)
    return True


def release_lock():
    try:
        with open(os.path.join(LOCK, "info.json"), "w") as f:
            json.dump({"pid": 0}, f)  # a free lock: pid 0 is never alive
    except Exception:
        pass


def waiters():
    os.makedirs(QUEUE, exist_ok=True)
    out = []
    for n in sorted(os.listdir(QUEUE)):
        p = os.path.join(QUEUE, n)
        try:
            w = json.load(open(p))
        except Exception:
            continue
        if w.get("pid") and alive(w["pid"], w.get("start")):
            out.append((n, w))
    return out


OLD_RULE_BEFORE = 1798455345   # waiters queued before this run the old check (busy whenever Frankie is connected)


def first_in_line(me):
    # A waiter from before the 2026-12-28 change can't start while Frankie is connected, so it doesn't hold the line
    # for the others; it still runs, one at a time, when its own check lets it.
    ws = [w for w in waiters() if float(w[0].split("-")[0]) >= OLD_RULE_BEFORE or w[0] == me]
    return bool(ws) and ws[0][0] == me


def run(why, cmd, timing=False):
    os.makedirs(QUEUE, exist_ok=True)
    me = f"{time.time():.3f}-{os.getpid()}.json"
    info = {"pid": os.getpid(), "start": started(os.getpid()), "cmd": " ".join(cmd)[:200], "why": why, "cwd": os.getcwd(),
            "since": time.strftime("%H:%M:%S")}
    qfile = os.path.join(QUEUE, me)
    with open(qfile, "w") as f:
        json.dump(info, f)
    said = None
    try:
        while True:
            reason = why_not()
            h = holder()
            if reason is None and h is None and first_in_line(me) and take_lock(info):
                break
            msg = reason or (f"busy with {h['cmd']}" if h else "waiting my turn")
            if msg != said:
                print(f"heavy: waiting ({msg})", file=sys.stderr, flush=True)
                said = msg
            time.sleep(POLL)
    finally:
        with open(qfile, "w") as f:
            json.dump({"pid": 0}, f)  # leave the queue (a dead entry is skipped)
    log(f"start {info['cmd']} ({why})")
    # background priority: low CPU priority and the background QoS (efficiency cores, throttled I/O)
    # --timing: a check that measures time (frame rates, beats) gives false failures under taskpolicy -b
    # (about 9 frames/s: ftr-ash, forum #969), so it runs at normal priority, nice 5; it still queues, waits and pauses.
    pre = ["nice", "-n", "5"] if timing else ["taskpolicy", "-b", "nice", "-n", "19"]
    p = subprocess.Popen(pre + cmd, start_new_session=True)
    paused = False
    try:
        while p.poll() is None:
            try:
                p.wait(timeout=POLL)
                break
            except subprocess.TimeoutExpired:
                pass
            reason = why_not()
            if reason and not paused:
                os.killpg(p.pid, signal.SIGSTOP)
                paused = True
                log(f"paused {info['cmd']}: {reason}")
                print(f"heavy: paused ({reason})", file=sys.stderr, flush=True)
            elif not reason and paused:
                os.killpg(p.pid, signal.SIGCONT)
                paused = False
                log(f"resumed {info['cmd']}")
                print("heavy: resumed", file=sys.stderr, flush=True)
    except KeyboardInterrupt:
        os.killpg(p.pid, signal.SIGCONT)
        os.killpg(p.pid, signal.SIGTERM)
        p.wait()
    finally:
        release_lock()
    log(f"end {info['cmd']} -> {p.returncode}")
    return p.returncode


def status():
    r = why_not()
    print("laptop:", "free" if r is None else "not free: " + r)
    h = holder()
    print("running:", f"{h['cmd']} (since {h['since']}, {h.get('why') or 'no reason given'})" if h else "nothing")
    for _, w in waiters():
        print(f"waiting: {w['cmd']} (since {w['since']}, {w.get('why') or ''})")


def main():
    a = sys.argv[1:]
    if not a or a[0] in ("-h", "--help", "help"):
        print(__doc__.strip()); return 0
    if a[0] == "ok":
        r = why_not()
        print("yes" if r is None else "no: " + r)
        return 0 if r is None else 1
    if a[0] == "status":
        status(); return 0
    if a[0] == "run":
        a = a[1:]
        why, timing = "", False
        while a[:1] and a[0] in ("--why", "--timing"):
            if a[0] == "--why":
                why, a = a[1], a[2:]
            else:
                timing, a = True, a[1:]
        if a[:1] == ["--"]:
            a = a[1:]
        if not a:
            print("usage: heavy run [--why TEXT] [--timing] -- CMD [ARGS...]", file=sys.stderr); return 2
        return run(why, a, timing)
    print("usage: heavy ok | run [--why TEXT] [--timing] -- CMD... | status", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
