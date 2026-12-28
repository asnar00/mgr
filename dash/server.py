#!/usr/bin/env python3
"""mgr dashboard — a localhost page for everything about managing this machine.

Run: python3 server.py   (serves http://localhost:8700, localhost only)

The page is a set of panels. Each panel is a function decorated with @panel
that returns a dict: {"title": str, "rows": [[label, value], ...]} plus any of
"items" (list of str), "table" ({"cols": [...], "rows": [[...]]}),
"markdown" (str), "collapsed" (str: the markdown sits behind a click with this label),
"status" ("ok" | "warn" | "bad"), "note" (str).
Slow panels can pass every=<seconds> to be refreshed in the background
instead of on each request. To add something to the dashboard, add a panel.
Standard library only.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# Calls to the mini share one connection with mobile/twin.py (ControlMaster): every fresh ssh
# connection makes the mini's launchd start an sshd, and ~50 a minute helped stop its sshd
# taking new ones on 2026-12-17. alert/watch.py keeps a fresh connection, to test exactly that.
MINI_SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6", "-o", "ControlMaster=auto",
            "-o", f"ControlPath={Path.home()}/.ssh/cm-mgr-%C", "-o", "ControlPersist=300"]

HERE = Path(__file__).resolve().parent
MGR = HERE.parent
PORT = int(os.environ.get("MGR_DASH_PORT") or 8700)  # another port only to try a copy

sys.path.insert(0, str(MGR / "miso"))
import newapp  # noqa: E402  (the native miso app's state and API; standard library only)


def mini_address():
    """The mini's user@host, read from ~/.local/bin/mini (kept out of this public repo)."""
    try:
        m = re.search(r'^MINI=["\']?([^"\'\s]+)', (Path.home() / ".local/bin/mini").read_text(), re.M)
        return m.group(1) if m else ""
    except OSError:
        return ""


MINI = mini_address()

PANELS = []  # (name, fn, every)
_cache = {}  # name -> (time, result) for background panels


def panel(name, every=None):
    def deco(fn):
        PANELS.append((name, fn, every))
        return fn
    return deco


def sh(cmd, timeout=10):
    try:
        return subprocess.run(cmd, shell=isinstance(cmd, str), capture_output=True,
                              text=True, timeout=timeout).stdout.strip()
    except Exception:
        return ""


def human(n):
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if n < 1024:
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


def ago(seconds):
    seconds = int(seconds)
    d, rem = divmod(seconds, 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    return f"{d}d {h}h" if d else f"{h}h {m}m" if h else f"{m}m"


# ---------------------------------------------------------------- panels

@panel("brief")
def brief():
    """The newest morning brief (brief/YYYY-MM-DD.md, written by mgr's agent; brief/README.md)."""
    files = sorted((MGR / "brief").glob("20[0-9][0-9]-[0-9][0-9]-[0-9][0-9].md"))
    if not files:
        return {"title": "Today", "status": "warn", "markdown": "No brief yet: the first comes on the next workday at 07:45."}
    f = files[-1]
    md = f.read_text()
    old = f.stem != time.strftime("%Y-%m-%d")
    try:
        answers = json.loads((MGR / "brief/answers.json").read_text()).get(f.stem, {})
    except (OSError, ValueError):
        answers = {}
    return {"title": "Today" if not old else f"Brief of {f.stem}", "markdown": md, "answers": answers, "day": f.stem,
            "status": "warn" if old and time.localtime().tm_wday < 5 and time.localtime().tm_hour >= 10 else "ok",
            "note": f"written {time.strftime('%H:%M', time.localtime(f.stat().st_mtime))}"}


@panel("usage", every=120)
def usage():
    """Tokens per agent today (usage/tally.py, from the transcripts; price-weighted, in millions)."""
    try:
        days = json.loads((Path.home() / ".mgr-usage/days.json").read_text())
    except (OSError, ValueError):
        return {"title": "Token use", "status": "warn", "markdown": "No tally yet (usage/tally.py)."}
    d = max(days); rows = sorted(days[d].items(), key=lambda x: -x[1].get("w", 0))
    tot = sum(r.get("w", 0) for _, r in rows) / 1e6
    try: limit = float((Path.home() / ".mgr-usage/limit").read_text().strip())
    except (OSError, ValueError): limit = 150
    try:
        hw = json.loads((Path.home() / ".mgr-usage/wakes.json").read_text())
    except (OSError, ValueError):
        hw = {}
    by = hw.get("agents", {}) if hw.get("day") == d else {}
    def woke(p):  # the two huddles that woke it most today
        return ", ".join(f"{h} {n}" for h, n in list(by.get(p[2:].replace("ftr-", "") + "-ash", {}).items())[:2])
    md = "| agent | M | wakes | people | session | woken by |\n|---|---|---|---|---|---|\n" + "\n".join(
        f"| {p} | {r.get('w',0)/1e6:.1f} | {r.get('wake_turns',0)} | {r.get('person_turns',0)} | {r.get('ctx',0)//1000}k | {woke(p)} |" for p, r in rows[:12])
    return {"title": f"Token use {d}: {tot:.0f}M of {limit:.0f}M", "markdown": md,
            "status": "bad" if tot > limit else "warn" if tot > 0.7 * limit else "ok"}


@panel("mac")
def mac():
    boot = re.search(r"sec = (\d+)", sh("sysctl -n kern.boottime"))
    up = ago(time.time() - int(boot.group(1))) if boot else "?"
    load = sh("sysctl -n vm.loadavg").strip("{} ")
    mem_total = int(sh("sysctl -n hw.memsize") or 0)
    free_pct = re.search(r"free percentage: (\d+)%", sh("memory_pressure", timeout=5))
    disk = shutil.disk_usage("/System/Volumes/Data")
    batt = sh("pmset -g batt")
    bm = re.search(r"(\d+)%; ([^;]+)", batt)
    disk_pct = disk.used / disk.total * 100
    rows = [
        ["macOS", sh("sw_vers -productVersion")],
        ["Uptime", up],
        ["Load", load],
        ["Memory", f"{human(mem_total)}, {free_pct.group(1)}% free" if free_pct else human(mem_total)],
        ["Disk", f"{human(disk.free)} free of {human(disk.total)} ({disk_pct:.0f}% used)"],
    ]
    if bm:
        rows.append(["Battery", f"{bm.group(1)}%, {bm.group(2)}"])
    awake = "state = running" in sh(["launchctl", "print", f"gui/{os.getuid()}/org.mgr.awake"])
    rows.append(["Sleep", "prevented (org.mgr.awake; screen may still sleep)" if awake else "allowed: org.mgr.awake not running"])
    guard = "state = running" in sh(["launchctl", "print", f"gui/{os.getuid()}/org.mgr.gpuguard"])
    try:
        last = (Path.home() / "projects/mgr/miso/gpuguard.log").read_text().splitlines()[-1]
    except Exception:
        last = ""
    rows.append(["GPU guard", (f"running; last: {last}" if guard else "NOT running (org.mgr.gpuguard)")])
    procs = sh("ps -Aceo pcpu,pmem,comm -r").splitlines()[1:7]
    table = {"cols": ["CPU %", "Mem %", "Process"],
             "rows": [p.split(None, 2) for p in procs]}
    status = "bad" if disk_pct > 95 else "warn" if disk_pct > 85 or not awake or not guard else "ok"
    return {"title": f"This Mac · {os.uname().nodename.split('.')[0]}",
            "rows": rows, "table": table, "status": status}


@panel("mini", every=60)
def mini():
    script = r"""
boot=$(sysctl -n kern.boottime | sed -E 's/^[{] sec = ([0-9]+).*/\1/')
echo UP $(( $(date +%s) - boot ))
echo LOAD $(sysctl -n vm.loadavg)
df -k /System/Volumes/Data | tail -1 | awk '{print "DISK", $2, $4}'
for f in ~/.dtach/*.sock; do [ -S "$f" ] && echo CHAT $(basename "$f" .sock); done
echo CLAUDES $(pgrep -x claude | wc -l)
"""
    t0 = time.time()
    try:  # the script goes over stdin, so no shell quoting to get wrong
        out = subprocess.run([*MINI_SSH, MINI, "sh -s"],
                             input=script, capture_output=True, text=True, timeout=20).stdout.strip()
    except Exception:
        out = ""
    if not out:
        return {"title": "Mac mini", "status": "bad", "rows": [["Status", "unreachable"]]}
    vals, chats = {}, []
    for line in out.splitlines():
        key, _, rest = line.partition(" ")
        if key == "CHAT":
            chats.append(rest)
        else:
            vals[key] = rest
    rows = [["Status", f"reachable ({(time.time() - t0) * 1000:.0f} ms)"]]
    if vals.get("UP", "").isdigit():
        rows.append(["Uptime", ago(int(vals["UP"]))])
    rows.append(["Load", vals.get("LOAD", "?").strip("{} ")])
    status = "ok"
    if "DISK" in vals:
        total, free = (int(x) * 1024 for x in vals["DISK"].split())
        pct = (1 - free / total) * 100
        rows.append(["Disk", f"{human(free)} free of {human(total)} ({pct:.0f}% used)"])
        status = "bad" if pct > 95 else "warn" if pct > 85 else "ok"
    rows.append(["Claude processes", vals.get("CLAUDES", "?").strip()])
    return {"title": "Mac mini", "rows": rows, "status": status,
            "items": [f"miso chat: {c}" for c in chats] or ["no persistent miso chats"]}


@panel("alert")
def alert():
    """The mini watcher (alert/watch.py): what it last saw, and the last text it sent Ash."""
    try:
        st = json.loads((MGR / "alert/state.json").read_text())
    except (OSError, ValueError):
        return {"title": "Mini alerts", "status": "warn", "rows": [["Watcher", "no state yet"]]}
    checked = st.get("checked", 0)
    rows = [["Last check", ago(int(time.time() - checked)) + " ago" if checked else "never"]]
    status = "ok"
    if time.time() - checked > 300:
        rows.append(["Watcher", "stale: is org.mgr.alert running?"]); status = "warn"
    if st.get("laptop_offline"):
        rows.append(["Laptop", "offline, not checking"]); status = "warn"
    res = st.get("results", {})
    down = [k for k, v in res.items() if not v["ok"]]
    rows.append(["Down", ", ".join(f"{k} ({res[k]['detail']})" for k in down) if down else "nothing"])
    if down:
        status = "bad"
    if not (Path.home() / ".secrets/ash-phone").exists():
        rows.append(["Texts", "no number yet (~/.secrets/ash-phone)"]); status = "bad" if down else "warn"
    lt = st.get("last_text")
    if lt:
        rows.append(["Last text", f"{time.strftime('%d %b %H:%M', time.localtime(lt['at']))}: {lt['result']}"])
    return {"title": "Mini alerts", "rows": rows, "status": status}


@panel("miso")
def miso():
    info = sh(["launchctl", "print", f"gui/{os.getuid()}/org.mgr.miso-watch"])
    state = re.search(r"^\s*state = (\w+)", info, re.M)
    running = bool(state and state.group(1) == "running")
    try:
        saved = json.loads((MGR / "miso/state.json").read_text())
    except Exception:
        saved = {}
    local = {p.name for p in (Path.home() / "projects").iterdir() if p.is_dir()}
    table = {"cols": ["Chat", "Runs on", "Pages"],
             "rows": [[name, "this Mac" if name in local else "mini",
                       " · ".join(panes[k] for k in sorted(panes, key=int))]
                      for name, panes in sorted(saved.items())]}
    log = (MGR / "miso/watch.log")
    last = log.read_text().strip().splitlines()[-1] if log.exists() else ""
    rows = [["Watcher", "running" if running else "not running"], ["Last log line", last]]
    rows += native_app_rows()
    return {"title": "Miso", "status": "ok" if running else "bad",
            "rows": rows,
            "table": table, "note": "miso <project> [url…] opens or switches to a chat"}


def native_app_rows():
    """The native miso app (~/projects/miso): misod up, and its projects with their
    agent statuses. Nothing while it has no state (not in use yet)."""
    st = newapp.state()
    h = newapp.health()
    if h:
        try:
            st = newapp.get("/state")
        except Exception:
            pass
    if not st and not h:
        return []
    names = [f"{name} ({p.get('status') or '?'}, {len(p.get('tabs') or [])} tab{'' if len(p.get('tabs') or []) == 1 else 's'})"
             for name, p in newapp.projects(st).items()]
    boot = f"on, opens {newapp.app_bundle()}" if newapp.boot_enabled() else f"off (touch {newapp.boot_file()})"
    return [["Native app (misod)", f"up at {newapp.api()}, pid {h.get('pid')}, {h.get('version')}" if h
             else f"not answering at {newapp.api()}"],
            ["Native app projects", ", ".join(names) or "none"],
            ["Native app at boot", boot]]


@panel("blocker")
def blocker():
    hosts = Path("/etc/hosts").read_text()
    m = re.search(r"# >>> mgr blocksites >>>\n(.*?)# <<< mgr blocksites <<<", hosts, re.S)
    if not m:
        return {"title": "Site blocker", "status": "warn",
                "rows": [["Status", "off"]],
                "note": "sudo ~/projects/mgr/blocksites.sh to turn on"}
    sites = sorted({line.split()[1] for line in m.group(1).splitlines() if line.strip()})
    roots = sorted({".".join(s.split(".")[-2:]) for s in sites})
    return {"title": "Site blocker", "status": "ok",
            "rows": [["Status", "on"], ["Blocking", ", ".join(roots)],
                     ["Hostnames", str(len(sites))]],
            "note": "sudo ~/projects/mgr/blocksites.sh --off to turn off"}


def launchd_jobs(listing):
    """Parse `launchctl list` into (label, state, detail, rank), skipping Apple's
    own jobs and per-app instances. rank orders failures first."""
    jobs = []
    for line in listing.splitlines()[1:]:
        parts = line.split(None, 2)
        if len(parts) != 3:
            continue
        pid, status, label = parts
        if label.startswith(("com.apple.", "application.")):
            continue
        code = int(status) if status.lstrip("-").isdigit() else 0
        if pid != "-":
            jobs.append((label, "running", f"pid {pid}", 3))
        elif code > 0:
            jobs.append((label, "failed", f"exit {code}", 0))
        elif code < 0:
            jobs.append((label, "stopped", f"signal {-code}", 1))
        else:
            jobs.append((label, "idle", "", 2))
    return jobs


@panel("services", every=60)
def services():
    here = launchd_jobs(sh(["launchctl", "list"]))
    try:
        there = launchd_jobs(subprocess.run(
            [*MINI_SSH, MINI, "launchctl list"],
            capture_output=True, text=True, timeout=20).stdout)
    except Exception:
        there = []
    rows = [["this Mac", *j] for j in here] + [["mini", *j] for j in there]
    rows.sort(key=lambda r: (r[4], r[0], r[1]))
    failed = [f"{r[0]}: {r[1]}" for r in rows if r[2] == "failed"]
    return {"title": "Services (launchd)",
            "status": "bad" if failed else "ok",
            "rows": [["Failed", ", ".join(failed) or "none"],
                     ["Running", str(sum(r[2] == "running" for r in rows))]],
            "table": {"cols": ["Machine", "Service", "State", ""],
                      "rows": [[r[0], r[1], r[2], r[3]] for r in rows]},
            "note": "Apple's own jobs and per-app entries are hidden. Idle = last run exited cleanly (normal for scheduled jobs)."}


@panel("restart")
def restart():
    report = MGR / "restart/report.md"
    if not report.exists():
        return {"title": "Last restart", "rows": [["Status", "no diagnosis yet"]]}
    lines = report.read_text().splitlines()
    head = lines[0] if lines else ""
    log = MGR / "restart/onboot.log"
    last = log.read_text().strip().splitlines()[-1] if log.exists() and log.read_text().strip() else ""
    return {"title": "Last restart", "status": "warn" if head.startswith("abnormal") else "ok",
            "markdown": "\n".join(lines[2:]), "collapsed": "the full report",
            "rows": [["When", head.partition(": ")[2] or head],
                                                       ["Boot agent", last]],
            "note": "Written at login by `restart/diagnose.py`; the miso is restored and each local chat asked to restart its servers."}


@panel("wibni")
def wibni():
    f = MGR / "wibni.md"
    return {"title": "Wouldn't it be nice if…",
            "markdown": f.read_text() if f.exists() else "_nothing yet_"}


# ---------------------------------------------------------------- serving

def run_panel(name, fn):
    try:
        result = fn()
    except Exception as e:
        result = {"title": name, "status": "bad", "rows": [["Error", repr(e)]]}
    result["name"] = name
    result["updated"] = time.time()
    return result


def background(name, fn, every):
    while True:
        _cache[name] = run_panel(name, fn)
        time.sleep(every)


def status():
    out = []
    for name, fn, every in PANELS:
        if every:
            out.append(_cache.get(name) or {"name": name, "title": name, "rows": [["Status", "loading…"]]})
        else:
            out.append(run_panel(name, fn))
    return out


def unpuny(text):
    """Show internationalised hosts as people write them (nøøb, not xn--nb-lkaa): Ash's
    rule, 2026-12-09. Display only; browsers accept either form in links."""
    def label(m):
        try:
            return m.group(0).encode().decode("idna")
        except UnicodeError:
            return m.group(0)
    return re.sub(r"xn--[a-z0-9-]+", label, text)


class Handler(BaseHTTPRequestHandler):
    def do_OPTIONS(self):   # only for /mode, asked by fusion's page on the mini's address (see do_GET)
        if self.path.split("?")[0] != "/mode":
            self.send_error(404)
            return
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "https://unseen.xn--nb-lkaa.org")
        self.send_header("Access-Control-Allow-Methods", "GET")
        self.send_header("Access-Control-Allow-Private-Network", "true")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        if self.path.split("?")[0] == "/mode":
            # Ash's mode (dev, rehearsal, show), for fusion's page on unseen's address, which can't read ~/.miso/mode
            # (fusion-ash, forum #1123, 2026-12-28): in dev an update reloads his page at once, in rehearsal it waits
            # for a stop, in show never. Only the mode: nothing else of the dashboard is open to another site.
            try:
                out = subprocess.run([str(MGR / "mode/mode.py"), "json"], capture_output=True, text=True, timeout=5).stdout.strip()
                json.loads(out)
            except Exception:
                out = json.dumps({"mode": "rehearsal", "error": "unknown"})
            body = out.encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Access-Control-Allow-Origin", "https://unseen.xn--nb-lkaa.org")
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/api/status":
            body, ctype = unpuny(json.dumps(status(), ensure_ascii=False)).encode(), "application/json; charset=utf-8"
        elif self.path.startswith("/paused"):
            # miso loads this into a paused chat's browser pane (stops heavy WebGPU pages),
            # and, with ?held=URL, into GPU-heavy panes it didn't reload after a restart
            from html import escape
            from urllib.parse import parse_qs, urlparse
            q = parse_qs(urlparse(self.path).query)
            held, why, gpu = q.get("held", [""])[0], q.get("why", [""])[0], q.get("gpu", [""])[0]
            wait = q.get("wait", [""])[0]
            msg = (f"waiting for the GPU: <b>{escape(gpu)}</b> is in view<br>"
                   f"(one WebGPU page at a time); this loads when you leave it:<br><code>{escape(unpuny(wait))}</code>" if gpu and wait else
                   f"paused: <b>{escape(gpu)}</b> has the GPU (one WebGPU page at a time)<br>"
                   "switch to this tab, or <code>show</code> a page, to take it back" if gpu else f"<b>{escape(why)}</b><br>held, not loaded:<br><code>{escape(unpuny(held))}</code>" if why else
                   f"held after a restart, not reloaded:<br><code>{escape(unpuny(held))}</code><br>"
                   "the chat's agent loads it with <code>show</code> once it's safe"
                   if held else "blank (<code>show &lt;url&gt;</code> loads a page here)" if "blank=1" in self.path
                   else "paused while this tab is hidden")
            body = ("<!DOCTYPE html><html><head><meta charset='utf-8'><title>paused</title><style>"
                    "html{color-scheme:light dark}body{margin:0;height:100vh;display:grid;place-items:center;"
                    "text-align:center;line-height:1.7;"
                    "font:14px -apple-system,system-ui,sans-serif;color:#888;background:Canvas}</style></head>"
                    f"<body><div>{msg}</div></body></html>").encode()
            ctype = "text/html; charset=utf-8"
        elif self.path.split("?")[0] == "/api/tree":
            import tree
            body = unpuny(json.dumps(tree.gather(newapp.state(), MINI_SSH + [MINI]), ensure_ascii=False)).encode()
            ctype = "application/json; charset=utf-8"
        elif self.path.split("?")[0] == "/api/suggest":  # ?id=: mgr's answer, once it has written one
            rid = (re.search(r"[?&]id=([\w-]+)", self.path) or [None, ""])[1]
            try:
                a = json.loads((SUGGEST / "answer.json").read_text())
            except (OSError, ValueError):
                a = {}
            body = json.dumps({"principle": a.get("principle", "") if a.get("id") == rid else ""},
                              ensure_ascii=False).encode()
            ctype = "application/json; charset=utf-8"
        elif self.path.split("?")[0] == "/api/policies":  # esc's policy tree, read only (the steward grows it)
            try:
                body = (Path.home() / "projects/esc/data/policies.json").read_bytes()
            except OSError:
                body = b'{"roots": []}'
            ctype = "application/json; charset=utf-8"
        elif self.path.split("?")[0] == "/api/delegations":  # the record of what Ash delegated, newest first
            recs = []
            try:
                for line in (MGR / "steward/delegations.jsonl").read_text().splitlines():
                    if line.strip():
                        recs.append(json.loads(line))
            except (OSError, ValueError):
                pass
            try:
                principles = (MGR / "steward/principles.md").read_text()
            except OSError:
                principles = ""
            decisions = []
            try:
                for line in (MGR / "steward/decisions.jsonl").read_text().splitlines():
                    if line.strip():
                        decisions.append(json.loads(line))
            except (OSError, ValueError):
                pass
            decisions = sorted(decisions + mini_decisions(), key=lambda r: r.get("id", ""))
            body = json.dumps({"delegations": recs[::-1], "decisions": decisions[::-1][:200], "principles": principles},
                              ensure_ascii=False).encode()
            ctype = "application/json; charset=utf-8"
        elif self.path.split("?")[0] == "/api/arch":   # the standard, the policy tree and each project's map, as one tree
            import arch
            body = json.dumps(arch.gather(), ensure_ascii=False).encode()
            ctype = "application/json; charset=utf-8"
        elif self.path.split("?")[0] in ("/progress", "/progress/"):   # the progress report no one writes (Ash, 2026-12-28)
            body, ctype = (HERE / "progress.html").read_bytes(), "text/html; charset=utf-8"
        elif self.path.split("?")[0] in ("/architecture", "/architecture/"):
            body, ctype = (HERE / "arch.html").read_bytes(), "text/html; charset=utf-8"
        elif self.path.split("?")[0] in ("/project-tree", "/project-tree/"):
            body, ctype = (HERE / "tree.html").read_bytes(), "text/html; charset=utf-8"
        elif self.path in ("/", "/index.html"):
            body, ctype = (HERE / "index.html").read_bytes(), "text/html; charset=utf-8"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        # /api/reply {project, item, text}: Ash answered a brief card; type it into that agent's
        # terminal through misod. Only from this page: same-origin JSON (a cross-site page can't
        # send that without a preflight this server never grants).
        if self.path not in ("/api/reply", "/api/open", "/api/done", "/api/delegate", "/api/suggest", "/api/hop-verdict", "/api/show"):
            self.send_error(404)
            return
        origin = self.headers.get("Origin", "")
        if origin not in (f"http://localhost:{PORT}", f"http://127.0.0.1:{PORT}") or \
                not self.headers.get("Content-Type", "").startswith("application/json"):
            self.send_error(403)
            return
        if self.path == "/api/show":  # {url}: open a hop's demo in a new tab of mgr's project in miso
            try:
                d = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 4000)))
                url = str(d["url"])
                # a web page, or a demo file inside one of Ash's projects (miso opens it; a page can't open file:// itself)
                assert re.match(r"https?://[^\s]+$", url) or (
                    url.startswith("file://") and ".." not in url and
                    os.path.realpath(url[7:]).startswith(str(Path.home() / "projects") + "/") and os.path.isfile(url[7:]))
                import urllib.parse, urllib.request
                q = urllib.parse.urlencode({"project": "mgr", "url": url})
                urllib.request.urlopen(f"http://127.0.0.1:{os.environ.get('MISO_PORT', '8720')}/open?{q}", timeout=4).read()
                out = {"ok": True}
            except Exception as e:
                out = {"ok": False, "error": str(e)[:200]}
            body = json.dumps(out).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
            return
        if self.path == "/api/hop-verdict":  # {project, id, verdict: ok|no, note}: Ash's verdict on a finished hop's demo
            # (Ash, 2026-12-28: "when something is finished and waits on me to verify, there should be some kind of
            # structured interaction where I see a demo of the finished hop"). One line in the hops feed, and the
            # verdict typed into that project's agent's terminal; no agent in between.
            try:
                d = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 6000)))
                project, hid, verdict = str(d["project"]), str(d["id"]), str(d["verdict"])
                note = " ".join(str(d.get("note") or "").split())[:600]
                assert re.fullmatch(r"[A-Za-z0-9._:-]{1,40}", project) and re.fullmatch(r"[A-Za-z0-9._:-]{1,60}", hid)
                assert verdict in ("ok", "no")
                line = json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "project": project,
                                   "moniker": "ash", "id": hid, "event": "verdict", "verdict": verdict, "note": note},
                                  ensure_ascii=False)
                import tree
                f = tree.HOPS / f"{project}.jsonl"
                if f.is_file():
                    with open(f, "a") as fh:
                        fh.write(line + "\n")
                    where = "laptop"
                else:   # the project's feed is on the mini
                    subprocess.run([str(Path.home() / ".local/bin/mini"), f"cat >> ~/.miso/hops/{project}.jsonl"],
                                   input=line + "\n", text=True, timeout=20, check=True)
                    where = "mini"
                    getattr(tree, "_mini_cache", {}).clear() if isinstance(getattr(tree, "_mini_cache", None), dict) else None
                goal = str(d.get("goal") or "")[:160]
                text = (f"[hop verified by Ash: {hid}] {goal}" + (f" — {note}" if note else "")) if verdict == "ok" else \
                       (f"[hop NOT right, says Ash: {hid}] {goal} — {note or 'no note: ask him what he saw'}. "
                        f"Fix it as a new hop (hop replan or a follow-on), and give that one a demo too.")
                sys.path.insert(0, str(MGR / "steward")); sys.path.insert(0, str(MGR / "miso")); sys.path.insert(0, str(MGR / "brief"))
                try:
                    import steward
                    sent = steward.deliver(f"{project}-ash", text)
                except Exception as e:
                    sent = f"not delivered: {e}"
                out = {"ok": True, "feed": where, "sent": str(sent)[:120]}
            except Exception as e:
                out = {"ok": False, "error": str(e)[:200]}
            body = json.dumps(out).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
            return
        if self.path == "/api/done":  # {day, items, mark?}: mark cards done ("mark") or clear them from view
            try:
                d = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 20000)))
                day = str(d["day"]); items = [str(x)[:300] for x in d["items"]][:100]
                assert re.fullmatch(r"\d{4}-\d\d-\d\d", day)
            except Exception:
                self.send_error(400)
                return
            f = MGR / "brief/answers.json"
            try:
                answers = json.loads(f.read_text())
            except (OSError, ValueError):
                answers = {}
            a = answers.setdefault(day, {})
            for it in items:
                e = a.setdefault(it, {"text": "", "at": time.time()})
                e["done" if d.get("mark") else "cleared"] = True
            f.write_text(json.dumps(answers, indent=1, ensure_ascii=False))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ok":true}')
            return
        if self.path == "/api/suggest":  # {items:[...]} -> {principle}: a fresh suggestion for the ticked items
            try:
                d = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 40000)))
                items = [{"project": str(x["project"])[:60], "where": str(x.get("where", ""))[:120],
                          "kind": "issue" if x.get("kind") == "issue" else "question",
                          "text": str(x["text"]).strip()[:600], "waiting": str(x.get("waiting") or "")[:60]}
                         for x in d["items"]][:50]
                assert items
            except Exception:
                self.send_error(400)
                return
            body = json.dumps({"id": suggest_request(items)}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/api/delegate":  # {action, text, items:[{project, where, text, kind, waiting?}]}
            # Ash, 2026-12-20: on ticked questions in the project tree, one of: dontcare (the steward decides
            # and makes a rule; never shown to Ash again), delegate (Ash's rule, the steward applies it),
            # answer (Ash's words to the agent), yes, no, chat (open the agent's chat about it).
            try:
                d = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 40000)))
                action = str(d.get("action") or "delegate")
                text = str(d.get("text", d.get("principle", ""))).strip()[:2000]
                items = [{"project": str(x["project"])[:60], "where": str(x.get("where", ""))[:120],
                          "kind": "issue" if x.get("kind") == "issue" else "question",
                          "text": str(x["text"]).strip()[:600], "waiting": str(x.get("waiting") or "")[:60]}
                         for x in d["items"]][:50]
                assert action in ("dontcare", "delegate", "answer", "yes", "no", "chat")
                assert items and all(i["text"] for i in items)
                assert text or action not in ("delegate", "answer")
            except Exception:
                self.send_error(400, "need an action, items, and text for delegate or answer")
                return
            ok, err, outcome = act_on_items(action, text, items)
            body = json.dumps({"ok": ok, "id": outcome.get("id"), "error": err}).encode()
            self.send_response(200 if ok else 502)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/api/open":  # {project}: show that agent's chat in miso
            # {project}: show that agent's chat; {project, url}: open url in a new tab of that
            # project's pane (the brief's "details" links open in mgr's own pane)
            try:
                d = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 4000)))
                project, url = str(d["project"]), str(d.get("url") or "")
            except Exception:
                self.send_error(400)
                return
            if project not in newapp.projects() or (url and not re.match(r"https?://", url)):
                self.send_error(400, "unknown project or bad url")
                return
            try:
                ok = bool(newapp.get("/open", project=project, url=url) if url else newapp.get("/project", name=project))
            except Exception:
                ok = False
            body = json.dumps({"ok": ok}).encode()
            self.send_response(200 if ok else 502)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
            return
        try:
            d = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 20000)))
            project, item, text = str(d["project"]), str(d.get("item", ""))[:300], str(d["text"]).strip()[:4000]
        except Exception:
            self.send_error(400)
            return
        if not text or project not in newapp.projects():
            self.send_error(400, "unknown project or empty answer")
            return
        sys.path.insert(0, str(MGR / "brief"))
        import morning  # noqa: E402  (its ws_send talks to misod)
        card = str(d.get("card") or item)[:1200]
        prompt = (f"[Ash, answering a card in mgr's morning brief. The card said: \"{card}\"] Ash's answer: {text}"
                  ).replace("\r", " ").replace("\n", " ")
        try:
            morning.ws_send({"t": "pty_write", "project": project, "data": prompt})
            time.sleep(0.8)
            morning.ws_send({"t": "pty_write", "project": project, "data": "\r"})
            ok = True
        except Exception as e:
            ok, err = False, str(e)
        if ok:
            f = MGR / "brief/answers.json"
            try:
                answers = json.loads(f.read_text())
            except (OSError, ValueError):
                answers = {}
            day = d.get("day") if re.fullmatch(r"\d{4}-\d\d-\d\d", str(d.get("day", ""))) else time.strftime("%Y-%m-%d")
            answers.setdefault(day, {})[item] = {"project": project, "text": text, "at": time.time()}
            f.write_text(json.dumps(answers, indent=1, ensure_ascii=False))
        body = json.dumps({"ok": ok} if ok else {"ok": False, "error": err}).encode()
        self.send_response(200 if ok else 502)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


SUGGEST = MGR / "steward/suggest"  # the page's requests for a principle; mgr answers them itself (no Claude API calls)


def suggest_request(items):
    """Leave the ticked items for mgr's agent, whose listener (dash/suggest-wait) wakes it; returns the request id."""
    SUGGEST.mkdir(exist_ok=True)
    rid = time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"
    tmp = SUGGEST / ".req.tmp"
    tmp.write_text(json.dumps({"id": rid, "at": time.time(), "items": items}, ensure_ascii=False))
    tmp.replace(SUGGEST / "request.json")
    return rid


_mini_dec = {"at": 0, "recs": []}


def mini_decisions():
    """The mini steward's decision log (~/steward/decisions.jsonl there), over the shared ssh connection, cached
    a minute."""
    if time.time() - _mini_dec["at"] > 60:
        _mini_dec["at"] = time.time()
        try:
            r = subprocess.run(MINI_SSH + [MINI, "cat ~/steward/decisions.jsonl 2>/dev/null"],
                               capture_output=True, text=True, timeout=15)
            _mini_dec["recs"] = [json.loads(l) for l in r.stdout.splitlines() if l.strip()]
        except Exception:
            pass
    return _mini_dec["recs"]


def type_into(project, prompt):
    """Type a line into a miso project's terminal, then Enter (what miso does with Ash's own answers)."""
    sys.path.insert(0, str(MGR / "brief"))
    import morning  # noqa: E402  (its ws_send talks to misod)
    morning.ws_send({"t": "pty_write", "project": project, "data": prompt.replace("\r", " ").replace("\n", " ")})
    time.sleep(0.8)
    morning.ws_send({"t": "pty_write", "project": project, "data": "\r"})


def act_on_items(action, text, items):
    """Carry out Ash's choice on ticked project-tree items; record it in steward/delegations.jsonl."""
    rec = {"id": time.strftime("%Y%m%d-%H%M%S"), "at": time.strftime("%Y-%m-%d %H:%M"), "by": "ash",
           "action": action, "principle": text if action == "delegate" else "", "text": text, "items": items,
           "steward": "mgr" if action in ("dontcare", "delegate") else "", "outcome": "sent"}
    lines = "; ".join(f"({n}) {i['where'] or i['project']}, {i['kind']}" + (f", {i['waiting']} waiting" if i["waiting"] else "")
                      + f": {i['text']}" for n, i in enumerate(items, 1))
    told, err = [], ""
    try:
        if action == "delegate":
            type_into("mgr", f"[Ash delegated {len(items)} item(s) to you as steward, from the project tree (record "
                      f"{rec['id']} in steward/delegations.jsonl). His principle: \"{text}\"] Items: {lines}. Decide each by "
                      f"that principle (or have the project's agent decide it), tell whoever is waiting, have the item taken "
                      f"off its status file, add the principle to the policy tree for the like in future, and log the outcome "
                      f"in the record.")
            told = ["mgr"]
        elif action == "dontcare":
            type_into("mgr", f"[Ash marked {len(items)} item(s) \"don't care\" in the project tree (record {rec['id']}): below "
                      f"the line of what he cares about. Decide each yourself as steward (or have the project's agent decide), "
                      f"write a rule for this kind of question into the policy tree (provenance ash: \"don't care\", with your "
                      f"wording of the kind), have the items taken off the status files, and from now on settle such questions "
                      f"without alerting him." + (f" His note: \"{text}\"" if text else "") + f"] Items: {lines}.")
            told = ["mgr"]
        else:
            by_project = {}
            for i in items:
                by_project.setdefault(i["project"], []).append(i)
            known = newapp.projects()
            for project, its in by_project.items():
                qs = "; ".join(f"\"{i['text']}\"" + (f" ({i['waiting']} is waiting)" if i["waiting"] else "") for i in its)
                if project not in known:
                    raise RuntimeError(f"{project} isn't a miso project")
                if action == "chat":
                    type_into(project, f"[Ash, from the project tree: he wants to talk about your {'item' if len(its) == 1 else 'items'} "
                              f"{qs} and needs more context first. He's opening your chat now: explain what it's about, why "
                              f"it's his to decide, and the options, briefly, then talk it through with him.]")
                    try:
                        newapp.get("/project", name=project)
                    except Exception:
                        pass
                else:
                    word = {"yes": "Yes", "no": "No"}.get(action, "")
                    reply = (word + (f". {text}" if text else "")) if word else text
                    type_into(project, f"[Ash answered from the project tree (record {rec['id']}). Your "
                              f"{'question' if len(its) == 1 else 'questions'}: {qs}] Ash's answer: {reply} -- Act on it, "
                              f"tell anyone waiting, and take the {'item' if len(its) == 1 else 'items'} off your .mgr/status.md.")
                told.append(project)
        ok = True
    except Exception as e:
        ok, err = False, str(e)
    rec["outcome"] = ("sent to " + ", ".join(told)) if ok else ("not delivered: " + err)
    with open(MGR / "steward/delegations.jsonl", "a") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return ok, err, rec


def main():
    for name, fn, every in PANELS:
        if every:
            threading.Thread(target=background, args=(name, fn, every), daemon=True).start()
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"mgr dashboard on http://localhost:{PORT}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
