#!/usr/bin/python3
"""newapp: mgr's side of the native miso app (~/projects/miso, its daemon misod).

The native app is replacing the iTerm2 layout in this folder, one project at a
time. A project has moved when it is in the app's state ($MISO_HOME/state.json,
default ~/.miso). Everything here is dormant until then: projects that aren't in
the app keep the iTerm2 behaviour. The contract (state file, HTTP API on
127.0.0.1:$MISO_PORT, default 8720) is ~/projects/miso/design/misod.md.

Standard library only: used by miso.py, show, restart/onboot.sh and the dashboard.

  newapp.py show <project> <pane|runner> <url>   # what `show` runs for a project in the app
  newapp.py status <project>                     # the project's tabs, as JSON (`miso status`)
  newapp.py has <project>                        # exit 0 if the project is in the app's state
  newapp.py healthy                              # exit 0 if misod answers /health
  newapp.py boot-enabled                         # exit 0 if the boot opt-in is on (see below)
  newapp.py app                                  # the app bundle to open at boot

Boot opt-in: the file $MISO_HOME/boot. While it exists, restart/onboot.sh starts
misod and opens the app after a restart, `miso --boot` (and `miso`) don't reopen
the app's projects in iTerm2, and the one-shot restart prompts for the app's
projects go to $MISO_HOME/prompts/<project> (with $MISO_HOME/prompts/ready
touched once they're written) instead of miso/prompts/. Its first line, if any,
is the app bundle to open (default /Applications/miso.app).
"""

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_APP = "/Applications/miso.app"


def home():
    return Path(os.environ.get("MISO_HOME") or Path.home() / ".miso").expanduser()


def api():
    return (os.environ.get("MISO_API") or f"http://127.0.0.1:{os.environ.get('MISO_PORT') or 8720}").rstrip("/")


def state_file():
    return Path(os.environ.get("MISO_STATE") or home() / "state.json")


def state():
    """The app's state as saved (no daemon needed), or {}."""
    try:
        return json.loads(state_file().read_text())
    except Exception:
        return {}


def projects(st=None):
    """{name: project} of the projects in the app's state."""
    return {p.get("name"): p for p in (st if st is not None else state()).get("projects", []) if p.get("name")}


def has(name):
    return bool(name) and name in projects()


def get(path, timeout=2, **params):
    """GET an API endpoint; returns the JSON reply (raises on errors and refusals)."""
    q = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    url = f"{api()}{path}" + (f"?{q}" if q else "")
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get("error")
        except Exception:
            msg = None
        raise RuntimeError(msg or f"HTTP {e.code} from {url}") from None


def health(timeout=1):
    """misod's /health reply if it answers {"ok": true}, else None."""
    try:
        h = get("/health", timeout=timeout)
        return h if isinstance(h, dict) and h.get("ok") is True else None
    except Exception:
        return None


def boot_file():
    return home() / "boot"


def boot_enabled():
    return boot_file().exists()


def app_bundle():
    try:
        first = boot_file().read_text().strip().splitlines()[0].strip()
    except Exception:
        first = ""
    return os.path.expanduser(first) if first else DEFAULT_APP


def moved(name):
    """True if the project has moved to the app for boot purposes: the opt-in
    is on and the project is in the app's state."""
    return boot_enabled() and has(name)


def prompts_dir():
    return home() / "prompts"


# ---------- show ----------

def show(project, pane, url):
    """`show` for a project in the app. pane "1": the project's selected tab (a
    new one if it has none). pane "N" (2 or more): the project's Nth tab, in tab
    order, opened if it has fewer; it is selected. "runner": a tab of its own,
    reused by later --runner shows (remembered in $MISO_HOME/show-runner.json),
    opened without taking the view from the selected tab (the app keeps hidden
    pages drawing, so no runner window is needed)."""
    t = get("/tabs", project=project)
    tabs = t.get("tabs") or []
    ids = [tab["id"] for tab in tabs]
    active = t.get("active_tab")
    if pane == "runner":
        f = home() / "show-runner.json"
        try:
            runners = json.loads(f.read_text())
        except Exception:
            runners = {}
        rid = runners.get(project)
        if rid in ids:
            get("/navigate", project=project, tab=rid, url=url)
            return f"show: sent {url} to {project}'s runner tab {rid} in miso"
        if url == "about:blank":
            return f"show: {project} has no runner tab in miso; nothing to blank"
        rid = get("/open", project=project, url=url)["id"]
        if active in ids:  # leave the view where it was
            get("/select", project=project, tab=active)
        runners[project] = rid
        f.write_text(json.dumps(runners))
        return f"show: opened {url} in a runner tab ({rid}) for {project} in miso"
    n = int(pane)
    if n <= 1:
        if active in ids:
            get("/navigate", project=project, tab=active, url=url)
            return f"show: sent {url} to {project}'s selected tab in miso"
        tid = get("/open", project=project, url=url)["id"]
        return f"show: opened {url} in a new tab ({tid}) for {project} in miso"
    if n <= len(ids):
        tid = ids[n - 1]
        get("/navigate", project=project, tab=tid, url=url)
        get("/select", project=project, tab=tid)
        return f"show: sent {url} to {project}'s tab {n} in miso"
    tid = get("/open", project=project, url=url)["id"]
    return f"show: opened {url} in a new tab ({tid}) for {project} in miso (it had {len(ids)})"


# ---------- status ----------

def status(project):
    """The project's tabs and agent status, as a dict (`miso status <project>`)."""
    h = health()
    if h:
        p = projects(get("/state")).get(project) or {}
        t = get("/tabs", project=project)
        tabs, active = t.get("tabs") or [], t.get("active_tab")
    else:  # misod down: what the saved state says
        p = projects().get(project) or {}
        tabs, active = p.get("tabs") or [], p.get("active_tab")
    return {"chat": project, "app": "miso", "misod": {"api": api(), "up": bool(h), **({"pid": h.get("pid"), "version": h.get("version")} if h else {})},
            "status": p.get("status"), "heavy": p.get("heavy"), "host": p.get("host"),
            "selected_tab": active,
            "tabs": [{"tab": i, "id": tab.get("id"), "url": tab.get("url"), "title": tab.get("title"),
                      "loading": tab.get("loading"), "selected": tab.get("id") == active}
                     for i, tab in enumerate(tabs, 1)],
            **({} if h else {"note": "misod is not answering; tabs are from the saved state"})}


def main():
    a = sys.argv[1:]
    cmd = a[0] if a else ""
    if cmd == "show" and len(a) == 4:
        try:
            print(show(a[1], a[2], a[3]))
        except Exception as e:
            sys.exit(f"show: miso refused: {e}")
    elif cmd == "status" and len(a) == 2:
        print(json.dumps(status(a[1]), indent=2))
    elif cmd == "has" and len(a) == 2:
        sys.exit(0 if has(a[1]) else 1)
    elif cmd == "healthy":
        sys.exit(0 if health() else 1)
    elif cmd == "boot-enabled":
        sys.exit(0 if boot_enabled() else 1)
    elif cmd == "app":
        print(app_bundle())
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
