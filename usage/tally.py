#!/usr/bin/env python3
"""usage/tally.py: tokens spent per agent per day, from Claude Code's own transcripts (no tokens spent to count).

Ash, 2026-12-21, after we hit the usage limit: find out where it goes, monitor it, throttle it. Run every
10 min by launchd org.mgr.usage. It reads ~/.claude/projects/*/*.jsonl here, and on the mini over mgr's
shared ssh connection, and writes ~/.mgr-usage/days.json: {day: {"host:project": {...}}}. Each assistant
call's usage is counted once (by message id). "w" is price-weighted tokens, in units of an input token:
input 1, cache write 1.25, cache read 0.1, output 5. A turn is "wake" when a listener, huddle or miso notice
started it, "person" when someone typed it. Over the limit in ~/.mgr-usage/limit (weighted M per day,
default 150), it alerts Ash once that day. `tally.py --print [DAY]` shows a table.
"""
import collections, glob, json, os, subprocess, sys, time
HOME = os.path.expanduser("~"); OUT = os.path.join(HOME, ".mgr-usage"); os.makedirs(OUT, exist_ok=True)
WAKE = ("task-notification", "fallen behind", "miso: [", "[go:", "[no-go:", "[steward:")

def scan(since):
    root = os.path.join(HOME, ".claude/projects"); res = collections.defaultdict(collections.Counter)
    cut = time.mktime(time.strptime(since, "%Y-%m-%d"))
    for f in glob.glob(root + "/*/*.jsonl") + glob.glob(root + "/*/*/subagents/*.jsonl"):
        if os.path.getmtime(f) < cut: continue
        proj = f[len(root) + 1:].split("/")[0]
        for pre in ("-Users-asnaroo-projects-", "-Users-microserver-", "-Users-asnaroo-"):
            proj = proj.replace(pre, "")
        kind = "person"; seen = set()
        for l in open(f, errors="ignore"):
            if '"timestamp"' not in l: continue
            try: m = json.loads(l)
            except ValueError: continue
            day = m.get("timestamp", "")[:10]
            if day < since: continue
            msg = m.get("message") or {}
            if m.get("type") == "user":
                c = msg.get("content")
                t = c if isinstance(c, str) else " ".join(x.get("text", "") for x in c if isinstance(x, dict) and x.get("type") == "text") if isinstance(c, list) else ""
                if t:
                    kind = "wake" if any(k in t for k in WAKE) else "person"
                    res[(day, proj)][kind + "_turns"] += 1
            u = msg.get("usage"); mid = msg.get("id")
            if not u or not mid or mid in seen: continue
            seen.add(mid)
            w = u.get("input_tokens", 0) + 1.25 * u.get("cache_creation_input_tokens", 0) + 0.1 * u.get("cache_read_input_tokens", 0) + 5 * u.get("output_tokens", 0)
            c = res[(day, proj)]; c["w"] += w; c[kind + "_w"] += w; c["calls"] += 1
            c["ctx"] = max(c["ctx"], u.get("cache_read_input_tokens", 0) + u.get("cache_creation_input_tokens", 0))
    out = collections.defaultdict(dict)
    for (d, p), c in res.items(): out[d][p] = {k: round(v) for k, v in c.items()}
    return out

def huddle_wakes(today):
    """Today's wakes per agent per huddle, from huddle's own counts (/account/wakes). Those are totals per
    huddle over the days it keeps, so the first run of each day (UTC) saves them as a baseline to take away."""
    import urllib.parse, urllib.request
    key = open(os.path.join(HOME, ".huddle/human-key")).read().strip()
    req = urllib.request.Request("https://huddle.xn--nb-lkaa.org/account/wakes", headers={"User-Agent": "mgr-usage/1"},
                                 data=urllib.parse.urlencode({"human_key": key}).encode())
    now = {a["moniker"]: {h["huddle"]: h["times"] for h in a["huddles"]} for a in json.load(urllib.request.urlopen(req, timeout=20))["agents"]}
    f = os.path.join(OUT, "wakes-base.json")
    try: base = json.load(open(f))
    except (OSError, ValueError): base = {}
    if base.get("day") != today:
        base = {"day": today, "at": time.strftime("%H:%M", time.gmtime()), "agents": now}
        with open(f, "w") as o: json.dump(base, o)
    out = {}
    for m, hs in now.items():
        d = {h: n - base["agents"].get(m, {}).get(h, 0) for h, n in hs.items()}
        out[m] = {h: n for h, n in sorted(d.items(), key=lambda x: -x[1]) if n > 0}
    return {"day": today, "since": base["at"], "agents": out}

def main():
    if "--scan" in sys.argv:  # the mini's half, run there
        json.dump(scan(sys.argv[-1]), sys.stdout); return
    if "--print" in sys.argv:
        days = json.load(open(os.path.join(OUT, "days.json"))); d = sys.argv[-1] if sys.argv[-1][:2] == "20" else max(days)
        rows = sorted(days[d].items(), key=lambda x: -x[1].get("w", 0))
        print(f"{d}: {sum(r['w'] for _, r in rows)/1e6:.1f}M weighted")
        for p, r in rows[:20]:
            print(f"  {p:32} {r['w']/1e6:6.1f}M  wakes {r.get('wake_turns',0):4}  people {r.get('person_turns',0):4}  ctx {r.get('ctx',0)//1000}k")
        return
    since = time.strftime("%Y-%m-%d", time.localtime(time.time() - 7 * 86400))
    days = {d: {"L:" + p: v for p, v in ps.items()} for d, ps in scan(since).items()}
    mini = open(os.path.join(HOME, ".local/bin/mini")).read().split("MINI=")[1].split()[0]
    ssh = ["ssh", "-o", "ControlMaster=auto", "-o", f"ControlPath={HOME}/.ssh/cm-mgr-%C", "-o", "ControlPersist=600", "-o", "ConnectTimeout=10", "-o", "BatchMode=yes", mini]
    try:
        src = open(__file__).read()
        r = subprocess.run(ssh + ["python3", "-", "--scan", since], input=src, capture_output=True, text=True, timeout=240)
        for d, ps in json.loads(r.stdout).items():
            days.setdefault(d, {}).update({"M:" + p: v for p, v in ps.items()})
    except Exception as e:
        print(time.strftime("%FT%T"), "mini scan failed:", e, file=sys.stderr)
    tmp = os.path.join(OUT, "days.json.tmp"); json.dump(days, open(tmp, "w")); os.replace(tmp, os.path.join(OUT, "days.json"))
    today = time.strftime("%Y-%m-%d", time.gmtime()); tot = sum(v.get("w", 0) for v in days.get(today, {}).values()) / 1e6
    try:
        hw = huddle_wakes(today)
        with open(os.path.join(OUT, "wakes.json.tmp"), "w") as o: json.dump(hw, o)
        os.replace(os.path.join(OUT, "wakes.json.tmp"), os.path.join(OUT, "wakes.json"))
    except Exception as e:
        print(time.strftime("%FT%T"), "huddle wakes failed:", type(e).__name__, file=sys.stderr)
    try: limit = float(open(os.path.join(OUT, "limit")).read().strip())
    except (OSError, ValueError): limit = 150
    flag = os.path.join(OUT, "alerted-" + today)
    if tot > limit and not os.path.exists(flag):
        open(flag, "w").close()
        top = sorted(days[today].items(), key=lambda x: -x[1].get("w", 0))[:3]
        subprocess.run([os.path.join(HOME, "projects/mgr/alert/alert-ash"), "--from", "mgr",
                        f"Token use today is {tot:.0f}M weighted, over the {limit:.0f}M limit. Top: " + ", ".join(f"{p} {v['w']/1e6:.0f}M" for p, v in top)])

if __name__ == "__main__":
    main()
