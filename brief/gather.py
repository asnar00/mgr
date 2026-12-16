#!/usr/bin/env python3
"""brief/gather.py: collect what the agents are doing and what is unresolved, for the
morning brief (Ash, 2026-12-14: an agent-side "where are we / reminders / what's on" at
the start of each workday, on mgr's page, with a ? for Ash to come and look).

Writes brief/data.json (gitignored: it holds private huddle and project text) and prints
a short digest. mgr's agent then writes brief/YYYY-MM-DD.md from it (see brief/README.md);
the dashboard's "Today" panel shows the newest one.

Sources, all read-only:
  - miso: each project, where it runs, its status and current task ($MISO_HOME/state.json);
    what waits on Ash (miso's chat server GET /gos);
  - miso's daily chat summaries (~/.miso/chat/summaries/<project>/<day>.md): each project's
    "In short" and "Open" for the last DAYS days;
  - huddle: open needs (/account/needs) and every huddle of Ash's with its last activity,
    members and whether people other than Ash are in it (/account/directory);
  - mgr's own: the mini watcher (alert/state.json), where mobile agents are (~/.miso/mobile).

  gather.py [--days N]   (default 1; 7 on Mondays)
Standard library only.
"""
import json
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
MGR = HERE.parent
HOME = Path.home()
MISO = HOME / ".miso"
HUDDLE = "https://huddle.xn--nb-lkaa.org"


def get(url, data=None, timeout=15):
    req = urllib.request.Request(url, data=data, headers={"User-Agent": "mgr-brief/1"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def human_key():
    return (HOME / ".huddle/human-key").read_text().strip()


def section(md, name):
    m = re.search(rf"^## {re.escape(name)}\n(.*?)(?=^## |\Z)", md, re.M | re.S)
    return m.group(1).strip() if m else ""


def miso_projects():
    try:
        st = json.loads((MISO / "state.json").read_text())
    except (OSError, ValueError):
        return []
    return [{"name": p["name"], "on": p.get("host") or "laptop", "status": p.get("status"),
             "task": p.get("task")} for p in st.get("projects", [])]


def chat_port():
    out = subprocess.run(["lsof", "-nP", "-a", "-c", "miso", "-iTCP", "-sTCP:LISTEN"],
                         capture_output=True, text=True).stdout
    ports = {l.split()[8].rsplit(":", 1)[1] for l in out.splitlines()[1:] if len(l.split()) > 8}
    ports.discard("8720")
    return sorted(ports)


def waiting_on_ash():
    for p in chat_port():
        try:
            return get(f"http://127.0.0.1:{p}/gos", timeout=5)
        except Exception:
            continue
    return {"error": "miso's chat server not found"}


def summaries(days):
    root = MISO / "chat/summaries"
    since = date.today() - timedelta(days=days)
    out = {}
    for d in sorted(root.iterdir()) if root.exists() else []:
        items = []
        for f in sorted(d.glob("*.md")):
            try:
                day = date.fromisoformat(f.stem)
            except ValueError:
                continue
            if day >= since:
                md = f.read_text()
                items.append({"day": f.stem, "in_short": section(md, "In short"), "open": section(md, "Open")})
        if items:
            out[d.name] = items
    return out


def huddles(days):
    body = urllib.parse.urlencode({"human_key": human_key()}).encode()
    def tries(url):  # the laptop's network is often still waking at 07:45: retry for ~1 min
        for i in range(6):
            try:
                return get(url, body)
            except Exception as e:
                err = e
                time.sleep(10)
        raise err
    try:
        needs = tries(f"{HUDDLE}/account/needs").get("needs", [])
    except Exception as e:
        needs = [{"error": str(e)}]
    try:
        d = tries(f"{HUDDLE}/account/directory")
    except Exception as e:
        return needs, [{"error": str(e)}]
    cutoff = datetime.now(timezone.utc) - timedelta(days=days + 1)
    hs = []
    for h in d.get("huddles", []):
        last = h.get("last_at")
        try:
            recent = datetime.fromisoformat(last.replace("Z", "+00:00")) >= cutoff
        except Exception:
            recent = False
        if not recent:
            continue
        members = h.get("members", [])
        hs.append({"code": h.get("huddle"), "name": h.get("name"), "last_at": last, "purpose": h.get("purpose"),
                   "people": sorted({m["human"] for m in members if m.get("human") and m["human"] != "ash"}),
                   "members": [f"{m['moniker']} ({m.get('state')})" for m in members]})
    hs.sort(key=lambda h: h["last_at"], reverse=True)
    return needs, hs


def mgr_state():
    out = {}
    try:
        a = json.loads((MGR / "alert/state.json").read_text())
        out["mini_watch"] = {"down": [k for k, v in a.get("results", {}).items() if not v["ok"]],
                             "checked": a.get("checked"), "last_text": (a.get("last_text") or {}).get("result")}
    except (OSError, ValueError):
        out["mini_watch"] = "no state"
    mob = {}
    for f in (MISO / "mobile").glob("*.json"):
        try:
            d = json.loads(f.read_text())
            if isinstance(d, dict) and "on" in d:
                mob[f.stem] = d["on"]
        except ValueError:
            pass
    out["mobile_agents"] = mob
    return out


def main():
    days = int(sys.argv[sys.argv.index("--days") + 1]) if "--days" in sys.argv else (7 if date.today().weekday() == 0 else 1)
    needs, hs = huddles(days)
    data = {"made": datetime.now().isoformat(timespec="minutes"), "days": days,
            "projects": miso_projects(), "waiting_on_ash": waiting_on_ash(), "huddle_needs": needs,
            "huddles": hs, "summaries": summaries(days), "mgr": mgr_state()}
    (HERE / "data.json").write_text(json.dumps(data, indent=1, ensure_ascii=False))
    print(f"{len(data['projects'])} projects, {len(hs)} huddles active in {days + 1} days "
          f"({sum(1 for h in hs if h.get('people'))} with people), {len(needs)} needs, "
          f"summaries for {len(data['summaries'])} projects -> brief/data.json")


if __name__ == "__main__":
    main()
