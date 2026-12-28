#!/usr/bin/env python3
"""The laptop's side of hop cards on the phone (see phone/server.py). A loop (launchd org.mgr.hops-sync): read the
cards from the dashboard's own data (the same rule as the progress page's "For you to verify"), send them to the
mini's server, and carry out what Ash pressed there: a verdict goes to the dashboard's /api/hop-verdict (the feed,
and the agent's terminal), Show me to /api/show (a tab in mgr's pane). The call is held by the server until he
presses something, so a press arrives at once. Nothing connects in to the laptop.

  sync.py            the loop
  sync.py --once     one pass, printed
The key is ~/.secrets/hops-key (never printed). HOPS_URL and MGR_DASH_PORT point it at test copies.
In show mode nothing is sent as an alert (cards still sync, silently).
"""
import json, os, re, subprocess, sys, time, urllib.request
from pathlib import Path

URL = os.environ.get("HOPS_URL") or "https://miso.xn--nb-lkaa.org"
DASH = f"http://localhost:{os.environ.get('MGR_DASH_PORT') or 8700}"
KEY = Path(os.environ.get("HOPS_KEY") or Path.home() / ".secrets/hops-key")
MGR = Path(__file__).resolve().parent.parent


def log(*a):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


def waiting(h):
    m = re.search(r"Waiting:\s*([^\n]+)", h.get("report") or "", re.I)
    w = m.group(1).strip().rstrip(".") if m else ""
    return "" if re.match(r"(nothing|no one|none|nobody|-)\b", w, re.I) else w


def cards():
    d = json.load(urllib.request.urlopen(DASH + "/api/tree", timeout=20))
    out = []

    def walk(n):
        for h in n.get("hops") or []:
            if h.get("state") == "done" and not h.get("verdict") and (h.get("demo") or h.get("see") or re.search(r"\bAsh\b", waiting(h))):
                out.append({"key": f"{n['name']}/{h['id']}", "project": n["name"], "id": h["id"], "goal": h.get("goal", ""),
                            "job": h.get("job", ""), "see": h.get("see") or waiting(h) or h.get("check", ""),
                            "report": h.get("report", ""), "demo": h.get("demo") or h.get("link") or "", "ended": h.get("ended")})
        for c in n.get("children") or []:
            walk(c)
    for r in d.get("roots") or []:
        walk(r)
    return sorted(out, key=lambda c: -(c["ended"] or 0))


def dash(path, body):
    req = urllib.request.Request(DASH + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "Origin": DASH})
    return json.load(urllib.request.urlopen(req, timeout=40))


def carry_out(a):
    if a["kind"] == "verdict":
        return dash("/api/hop-verdict", {k: a.get(k, "") for k in ("project", "id", "goal", "verdict", "note")})
    if a["kind"] == "show":
        return dash("/api/show", {"url": a["url"]})
    return {"ok": False, "error": "unknown action"}


def mode():
    try:
        return subprocess.run([str(MGR / "mode/mode.py"), "get"], capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception:
        return ""


def once(done, wait=25):
    body = {"cards": cards(), "done": sorted(done), "wait": wait, "alert": mode() != "show"}
    req = urllib.request.Request(URL + "/sync", data=json.dumps(body).encode(), headers={
        "Content-Type": "application/json", "X-Hops-Key": KEY.read_text().strip(), "User-Agent": "hops-sync/1"})
    r = json.load(urllib.request.urlopen(req, timeout=wait + 20))
    for a in r.get("actions", []):
        if a["n"] in done:
            continue
        try:
            res = carry_out(a)
        except Exception as e:
            res = {"ok": False, "error": str(e)}
        log(a["kind"], a.get("project", ""), a.get("id", a.get("url", "")), a.get("verdict", ""), "->", res)
        done.add(a["n"])   # carried out or refused, it isn't tried twice: a verdict typed twice would be worse
    return len(body["cards"]), r


if __name__ == "__main__":
    if "--once" in sys.argv:
        n, r = once(set(), wait=0)
        print(f"{n} cards sent; {len(r.get('actions', []))} actions; {r.get('subs', 0)} phones take alerts")
        sys.exit(0)
    log("hops sync started ->", URL)
    DONE = Path.home() / ".miso/hops-sync-done.json"   # kept across restarts, so no verdict is ever typed twice
    try:
        done = set(json.loads(DONE.read_text()))
    except (OSError, ValueError):
        done = set()
    bad = 0
    while True:
        try:
            before = len(done)
            once(done)
            if len(done) != before:
                DONE.write_text(json.dumps(sorted(done)[-300:]))
            bad = 0
            if len(done) > 500:
                done = set(sorted(done)[-200:])
        except Exception as e:
            bad += 1
            if bad in (1, 20) or bad % 200 == 0:
                log("can't sync:", e)
            time.sleep(min(60, 5 * bad))
