#!/usr/bin/env python3
"""mgr's listener watchdog (Ash, 2026-12-20, part of "what happens if you (mgr) are down").

mgr's agent runs background listeners that wake it: `hud listen` (its huddles, as steward) and
`dash/suggest-wait` (the project tree's requests for a principle). If one isn't running, asks reach mgr
but nothing wakes it. This checks every 2 minutes (launchd org.mgr.watchdog) and, when one is missing,
types a reminder into mgr's miso terminal, at most once per 15 minutes per listener. It never starts the
listeners itself: they must be the agent's own background commands, or they wake nobody.

  watchdog.py --check   say what's running, change nothing
"""
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
MGR = HERE.parent
STATE = HERE / ".watchdog.json"
LOG = HERE / "watchdog.log"
LISTENERS = {
    "huddle listener": ("huddle/listen.sh", "hud listen"),
    "principle listener": ("dash/suggest-wait", "~/projects/mgr/dash/suggest-wait"),
}
QUIET_S = 15 * 60


def running(pattern):
    return subprocess.run(["pgrep", "-f", pattern], capture_output=True).returncode == 0


def log(msg):
    with open(LOG, "a") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")


POLICIES = Path.home() / "projects/esc/data/policies.json"


def push_policies(st):
    """Keep the mini steward's read-only copy of the policy tree current (it reads ~/steward/policies.json)."""
    try:
        m = POLICIES.stat().st_mtime
    except OSError:
        return
    if m == st.get("policies_pushed"):
        return
    r = subprocess.run([str(MGR / "mini-put.sh"), str(POLICIES), "steward/"], capture_output=True, text=True, timeout=60)
    if r.returncode == 0:
        st["policies_pushed"] = m
        log("policy tree copied to the mini steward")
    else:
        log(f"couldn't copy the policy tree to the mini: {(r.stderr or r.stdout).strip()[:200]}")


def main():
    status = {name: running(pat) for name, (pat, _) in LISTENERS.items()}
    if "--check" in sys.argv:
        for k, v in status.items():
            print(f"{k}: {'running' if v else 'NOT running'}")
        return
    sys.path.insert(0, str(MGR / "miso"))
    sys.path.insert(0, str(MGR / "brief"))
    import newapp
    try:
        mgr = next((p for p in newapp.state().get("projects", []) if p["name"] == "mgr"), None)
    except Exception:
        mgr = None
    try:
        st = json.loads(STATE.read_text())
    except (OSError, ValueError):
        st = {}
    now = time.time()
    try:
        push_policies(st)
    except Exception as e:
        log(f"policies: {e}")
    if not mgr or mgr.get("status") in (None, "stopped", "exited"):
        STATE.write_text(json.dumps(st))
        return  # mgr's session isn't there: nothing to remind (the deputy steward covers)
    # a listener is briefly down every time it wakes mgr (until mgr starts it again): only count one gone 4+ minutes
    gone = st.setdefault("gone", {})
    for k, ok in status.items():
        if ok:
            gone.pop(k, None)
        else:
            gone.setdefault(k, now)
    missing = [k for k, ok in status.items()
               if not ok and now - gone[k] >= 4 * 60 and now - st.get(k, 0) >= QUIET_S]
    if missing:
        import morning
        cmds = "; ".join(f"{k}: `{LISTENERS[k][1]}`" for k in missing)
        text = (f"[mgr's watchdog: not running: {cmds}. Start each as a background command "
                f"(run_in_background), or asks reach you without waking you.]")
        try:
            morning.ws_send({"t": "pty_write", "project": "mgr", "data": text})
            time.sleep(0.8)
            morning.ws_send({"t": "pty_write", "project": "mgr", "data": "\r"})
            for k in missing:
                st[k] = now
            log("reminded: " + ", ".join(missing))
        except Exception as e:
            log(f"couldn't remind ({e}): " + ", ".join(missing))
    STATE.write_text(json.dumps(st))


if __name__ == "__main__":
    main()
