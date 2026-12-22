#!/usr/bin/env python3
"""Show mode (Ash, 2026-12-18): one command before a set, one after.

  show-mode check   what's running that would get in the way, and what "on" would do; changes nothing
  show-mode on      quit apps that can take the mic or add an audio engine, silence alert sounds,
                    pause mgr's background jobs and esc's listener, tell the agents to stand down,
                    then check the sound path
  show-mode off     undo it: restart what was paused, restore the alert volume, tell the agents

Why: on 17 Dec, macOS rearranged the audio devices whenever an app opened the mic (a WhatsApp
call, 19:15 and 20:01), and the sound dropped for up to 0.6 s. So nothing that can open the mic
runs during a set. miso does its own part: while ~/.miso/show-mode exists it refuses
camera and mic to every tab, and reloads any tab that had them. The show goes out through an external soundcard (no Dante), so Dante's apps
and Kii Volume (which only feeds Dante) are quit too.

Apps quit by "on" are not reopened by "off": Ash is removing the problem apps from the show
laptop. Other projects' agents are paused only if they can use the mic (esc's hear); the rest
are asked, through the forum and the flag file ~/.miso/show-mode, to make no builds, tests,
deploys, downloads or page loads until show mode is off.
Standard library only. State in show/state.json (gitignored).
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE = HERE / "state.json"
FLAG = Path.home() / ".miso" / "show-mode"
UID = os.getuid()

# Apps that can open the mic (or ring through it), and apps that add an audio engine.
QUIT_APPS = ["WhatsApp", "FaceTime", "zoom.us", "Microsoft Teams", "Slack", "Discord", "Skype",
             "Signal", "Telegram", "Webex", "Dante Controller", "Dante Virtual Soundcard",
             "Kii Volume"]
# Launchd jobs paused for the set: mgr's copying, publishing and scheduled jobs, and esc's
# speech listener (it opens the mic). Not the dashboard, the alert watcher or gpuguard:
# they're light, and they matter if something goes wrong.
PAUSE_JOBS = ["org.mgr.twin", "org.mgr.publish", "org.mgr.brief", "org.mgr.minirestart",
              "org.esc.hear"]
FRANKIE = "http://127.0.0.1:5181/pad/status"


def run(*cmd, timeout=30):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout + r.stderr).strip()
    except subprocess.TimeoutExpired:
        return 124, "timed out"


def osa(script):
    return run("osascript", "-e", script)


def app_running(name):
    # lsappinfo, not AppleScript: asking AppleScript about an app that isn't installed
    # can put up a "Where is …?" dialog
    rc, out = run("lsappinfo", "find", f"name={name}")
    return rc == 0 and "ASN:" in out


def job_loaded(label):
    return run("launchctl", "print", f"gui/{UID}/{label}")[0] == 0


def plist(label):
    p = Path.home() / "Library/LaunchAgents" / f"{label}.plist"
    return p if p.exists() else None


def alert_volume():
    rc, out = osa("alert volume of (get volume settings)")
    return int(out) if rc == 0 and out.isdigit() else None


def default_output():
    rc, out = run("system_profiler", "SPAudioDataType", "-json", timeout=60)
    try:
        for x in json.loads(out)["SPAudioDataType"][0]["_items"]:
            if x.get("coreaudio_default_audio_output_device") == "spaudio_yes":
                return x.get("_name"), x.get("coreaudio_device_srate")
    except Exception:
        pass
    return None, None


def frankie():
    rc, out = run("curl", "-s", "--max-time", "3", FRANKIE)
    try:
        hud = json.loads(out).get("hud")
    except Exception:
        return "not answering"
    if not hud:
        return "his page is closed"
    return "playing" if (hud.get("transport") or {}).get("playing") else "page open, not playing"


def power():
    _, out = run("pmset", "-g", "batt")
    src = "mains" if "AC Power" in out else "battery"
    _, lp = run("pmset", "-g")
    low = any(l.split()[-1] == "1" for l in lp.splitlines() if "lowpowermode" in l)
    return src, low


def post(text):
    try:
        tok = json.load(open(Path.home() / ".huddle/forum-4nfna2-mgr-ash.json"))["token"]
        # urllib, not curl: a token on a command line shows in the process list
        import urllib.request
        req = urllib.request.Request("https://huddle.xn--nb-lkaa.org/forum-4nfna2/send", data=text.encode(),
                                     headers={"Authorization": "Bearer " + tok, "User-Agent": "mgr-show/1"})
        return '"id"' in urllib.request.urlopen(req, timeout=20).read().decode()
    except Exception:
        return False


def report_path():
    """The checks that matter for the sound, as (ok, line) pairs."""
    out = []
    dev, rate = default_output()
    out.append((dev is not None and "MacBook Pro Speakers" not in dev and "Dante" not in dev,
                f"sound goes to: {dev or 'unknown'}" + (f" at {rate} Hz" if rate else "")
                + ("" if dev and "MacBook Pro Speakers" not in dev and "Dante" not in dev
                   else "  <- should be the external soundcard")))
    src, low = power()
    out.append((src == "mains", f"power: {src}" + ("" if src == "mains" else "  <- plug it in")))
    out.append((not low, "Low Power Mode: " + ("on  <- turn it off" if low else "off")))
    left = [a for a in QUIT_APPS if app_running(a)]
    out.append((not left, "mic and audio apps running: " + (", ".join(left) if left else "none")))
    dvs = run("pgrep", "-x", "dvs_ape")[0] == 0
    out.append((not dvs, "Dante's audio engine: " + ("running  <- press Stop in Dante Virtual Soundcard"
                                                     " (quitting its window may leave the engine on)" if dvs else "stopped")))
    out.append((True, f"Frankie: {frankie()}"))
    av = alert_volume()
    out.append((av == 0, f"alert sounds: {av}" + ("" if av == 0 else "  <- would play through the soundcard")))
    return out


def check():
    st = json.loads(STATE.read_text()) if STATE.exists() else None
    print("show mode is", "ON since " + st["since"] if st else "off")
    print("\nNow:")
    for ok, line in report_path():
        print(("  ok  " if ok else "  !!  ") + line)
    print("\n'on' would:")
    for a in QUIT_APPS:
        if app_running(a):
            print(f"  quit {a}")
    print(f"  set the alert volume to 0 (now {alert_volume()})")
    for j in PAUSE_JOBS:
        if job_loaded(j):
            print(f"  pause {j}")
    print("  post in the forum that show mode is on, and write ~/.miso/show-mode")
    other = sorted(p.stem for p in (Path.home() / "Library/LaunchAgents").glob("*.plist")
                   if p.stem not in PAUSE_JOBS and not p.stem.startswith(("org.mgr.", "com.google", "com.apple")))
    print("\nLeft running, asked to stand down through the forum: " + ", ".join(other))
    print("By hand, if wanted: Focus / Do Not Disturb on (so no banners over Frankie).")


def on():
    if STATE.exists():
        print("show mode is already on; 'show-mode off' first"); return 1
    st = {"since": time.strftime("%Y-%m-%d %H:%M"), "alert_volume": alert_volume(),
          "paused": [], "quit": []}
    STATE.write_text(json.dumps(st, indent=1))  # saved first, so 'off' works even if this stops
    for a in QUIT_APPS:
        if app_running(a):
            osa(f'tell application "{a}" to quit')
            st["quit"].append(a)
    time.sleep(3)
    for a in st["quit"]:
        if app_running(a):
            print(f"  {a} didn't quit; quit it by hand")
    osa("set volume alert volume 0")
    for j in PAUSE_JOBS:
        if job_loaded(j) and plist(j):
            rc, out = run("launchctl", "bootout", f"gui/{UID}/{j}")
            if rc == 0:
                st["paused"].append(j)
            else:
                print(f"  couldn't pause {j}: {out[:120]}")
    STATE.write_text(json.dumps(st, indent=1))
    FLAG.write_text(json.dumps({"since": st["since"], "by": "mgr show-mode"}) + "\n")
    posted = post("All agents: mgr-ash. **Show mode is on** (Ash is about to play). Until mgr-ash says it's off: "
                  "no builds, tests, deploys, downloads, page loads, restarts or anything heavy on the laptop, "
                  "and nothing that opens the mic. Read-only and quiet work only. The flag is ~/.miso/show-mode.")
    print("show mode ON: quit " + (", ".join(st["quit"]) or "nothing") + "; paused "
          + (", ".join(st["paused"]) or "nothing") + "; alert sounds off; "
          + ("agents told." if posted else "couldn't post to the forum, so tell the agents."))
    print("\nThe sound path:")
    for ok, line in report_path():
        print(("  ok  " if ok else "  !!  ") + line)
    return 0


def off():
    if not STATE.exists():
        print("show mode is off"); return 0
    st = json.loads(STATE.read_text())
    for j in st.get("paused", []):
        p = plist(j)
        if p and not job_loaded(j):
            rc, out = run("launchctl", "bootstrap", f"gui/{UID}", str(p))
            if rc:
                print(f"  couldn't restart {j}: {out[:120]}")
    if st.get("alert_volume") is not None:
        osa(f"set volume alert volume {st['alert_volume']}")
    FLAG.unlink(missing_ok=True)
    STATE.unlink()
    posted = post("All agents: mgr-ash. **Show mode is off.** Carry on as normal.")
    print("show mode OFF: restarted " + (", ".join(st.get("paused", [])) or "nothing")
          + "; alert sounds back; " + ("agents told." if posted else "couldn't post to the forum."))
    print("Calls in miso's tabs: miso refused the mic during the set, and Chromium remembers that per site\n"
          "until miso's window restarts. Restart miso's window to make calls there again.")
    if st.get("quit"):
        print("Not reopened (open them yourself if you want them): " + ", ".join(st["quit"]))
    return 0


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "check"
    sys.exit({"check": lambda: check() or 0, "on": on, "off": off}.get(cmd, lambda: print(__doc__) or 2)())
