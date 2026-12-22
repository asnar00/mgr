#!/usr/bin/env python3
"""Monthly restart of the mac mini (Ash, 2026-12-14: auto-login, a restart, then monthly).

Launchd `org.mgr.minirestart` runs this on the laptop every Tuesday at 10:30; it goes ahead only
in the first week of the month (so: the first Tuesday), and only from the laptop, so mgr's side
can watch the mini come back. It does what was done by hand on 2026-12-15:

  1. waits (up to 30 min) until every agent miso shows on the mini is idle;
  2. posts a heads-up in the forum, waits 3 minutes;
  3. leaves each mini agent a one-shot prompt and its newest conversation's id
     (~/.miso/prompts/<project>[.resume] on the mini, read by deskattach within 10 minutes),
     so each resumes its own conversation knowing what happened;
  4. `sudo -n shutdown -r now` on the mini;
  5. waits for ssh, checks the sites (alert/watch.py --once) and the agents' dtach sessions,
     and posts the result in the forum.

Known: vert.nøøb.org stays 502 after any restart until Ash unlocks the `spherical` volume by hand
(by Ash's choice), and the WhatsApp bridge may wait on a macOS prompt at the mini's screen.

  minirestart.py            the scheduled run (first week of the month only): asks for Ash's go, doesn't restart
  minirestart.py --now      run it now, whatever the date
  minirestart.py --check    say what it would do, change nothing
Log: restart/minirestart.log.
"""
import json, os, subprocess, sys, time, urllib.request
from datetime import datetime
from pathlib import Path

MGR = Path(__file__).resolve().parent.parent
HOME = Path.home()
MINI = str(HOME / ".local/bin/mini")
HUDDLE = "https://huddle.xn--nb-lkaa.org"
FORUM = "forum-4nfna2"
MISO = "http://127.0.0.1:8720"
LOG = MGR / "restart/minirestart.log"

PROMPT = ("mgr-ash: the mac mini was just restarted on purpose (its monthly restart, which Ash agreed, "
          "to clear swap). You are resuming your own conversation. Check that whatever you had running is "
          "back (your servers, launchd agents, listeners), restart your huddle wait loops from the last id "
          "you handled, and say so in the forum if anything did not come back.")

# On the mini: for each dtach'd agent, its project name and newest conversation id, found the way
# deskattach finds its folder (~/mirror, ~/projects, ~, ~/unseen-tracks) and names it for Claude.
SESSIONS = r'''
for s in ~/.dtach/*.sock; do
  n=$(basename "$s" .sock); n=${n%.mirror}
  for d in ~/mirror/$n ~/projects/$n ~/$n ~/unseen-tracks/${n%-agent} ""; do [ -d "$d" ] && break; done
  [ -z "$d" ] && continue
  c=$(cd "$d" && pwd -P | sed 's/[^A-Za-z0-9]/-/g')
  f=$(ls -t ~/.claude/projects/"$c"/*.jsonl 2>/dev/null | head -1)
  [ -n "$f" ] && echo "$n $(basename "$f" .jsonl)"
done
'''


def log(msg):
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
    print(line, flush=True)
    with LOG.open("a") as f:
        f.write(line + "\n")


def mini(script, timeout=60):
    r = subprocess.run([MINI, "bash", "-s"], input=script, capture_output=True, text=True, timeout=timeout)
    return r.returncode, r.stdout


def mini_up():
    try:
        return "up" in mini("uptime", timeout=20)[1]
    except subprocess.TimeoutExpired:
        return False


def busy_on_mini():
    with urllib.request.urlopen(MISO + "/state", timeout=10) as r:
        d = json.load(r)
    on_mini = [p for p in d.get("projects", []) if isinstance(p, dict) and
               ((p.get("place") or {}).get("on") == "mini" or p.get("host") == "mini" or p.get("remote"))]
    names = {p.get("name") for p in on_mini}
    # miso's state doesn't always mark where a project runs: fall back to the dtach sessions
    rc, out = mini("ls ~/.dtach/ 2>/dev/null")
    names |= {x.removesuffix(".sock").removesuffix(".mirror") for x in out.split()}
    return [p.get("name") for p in d.get("projects", []) if isinstance(p, dict)
            and p.get("name") in names and p.get("status") == "working"]


def post(text):
    tok = json.loads((HOME / f".huddle/{FORUM}-mgr-ash.json").read_text())["token"]
    req = urllib.request.Request(f"{HUDDLE}/{FORUM}/send", data=("mgr-ash: " + text).encode(),
                                 headers={"Authorization": "Bearer " + tok})
    try:
        urllib.request.urlopen(req, timeout=20).read()
    except OSError as e:
        log(f"forum post failed: {e}")


def ask_for_go():
    """The month's restart is due: have mgr's agent ask Ash. It runs `minirestart.py --now` on his go."""
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "brief"))
    import morning
    morning.ws_send({"t": "pty_write", "project": "mgr", "data":
        "[monthly mini restart due] Ask Ash for his go with a go-request line (sites and huddle are away a minute or "
        "two; vert needs its drive unlocked by hand after). Not while people are busy in a huddle or anything is live. "
        "On his go, run python3 restart/minirestart.py --now."})
    time.sleep(1)
    morning.ws_send({"t": "pty_write", "project": "mgr", "data": "\r"})
    log("monthly mini restart: due, asked mgr's agent to get Ash's go")


def main():
    now, check = "--now" in sys.argv, "--check" in sys.argv
    if not now and not check and datetime.now().day > 7:
        return  # not the first week of the month
    if not now and not check:  # Ash, 2026-12-22: "yes, but on my go": the schedule only asks
        ask_for_go()
        return
    if not mini_up():
        log("mini not answering ssh: not restarting it (the alert watcher deals with a down mini)")
        return
    sessions = mini(SESSIONS)[1].split("\n")
    sessions = [l.split() for l in sessions if len(l.split()) == 2]
    if check:
        print("would wait for idle, post in the forum, then resume these on the mini after the restart:")
        for n, s in sessions:
            print(f"  {n}: {s}")
        print("busy now:", busy_on_mini() or "nobody")
        return
    log("monthly mini restart: starting")
    for _ in range(60):
        busy = busy_on_mini()
        if not busy:
            break
        time.sleep(30)
    else:
        log(f"gave up: still busy after 30 min: {busy}")
        post(f"the mini's monthly restart is skipped: {', '.join(busy)} stayed busy for 30 minutes. "
             "I'll tell Ash in the brief.")
        return
    post("heads-up: the mac mini's monthly restart is in 3 minutes. Its sites and agents go away for "
         "a minute or two; mini agents come back resuming their own conversations. Everyone else: "
         "huddle is down meanwhile, so keep your /wait loops retrying. I'll post when it's back.")
    time.sleep(180)
    sessions = [l.split() for l in mini(SESSIONS)[1].split("\n") if len(l.split()) == 2]
    script = "mkdir -p ~/.miso/prompts\n" + "".join(
        f"printf '%s\\n' {json.dumps(PROMPT)} > ~/.miso/prompts/{n}\n"
        f"printf '%s\\n' {s} > ~/.miso/prompts/{n}.resume\n" for n, s in sessions)
    mini(script)
    log(f"prompts left for {', '.join(n for n, _ in sessions)}; restarting")
    try:
        mini("sudo -n shutdown -r now", timeout=30)
    except subprocess.TimeoutExpired:
        pass
    time.sleep(30)
    for _ in range(60):
        if mini_up():
            break
        time.sleep(10)
    else:
        log("mini not back after 10 minutes")
        post("the mini has not come back 10 minutes after its monthly restart. The alert watcher "
             "will text Ash; I'm looking.")
        return
    time.sleep(60)  # let LaunchAgents and the tunnel settle
    w = subprocess.run([sys.executable, str(MGR / "alert/watch.py"), "--once"], capture_output=True, text=True)
    try:
        res = json.loads(w.stdout)
        bad = [k for k, v in res.items() if not v[0]]
    except (ValueError, AttributeError, KeyError, IndexError):
        bad = ["(watch.py output unreadable)"]
    rc, out = mini("uptime; sysctl -n vm.swapusage; ls ~/.dtach/")
    log(f"back: {out.strip()!r}; failing: {bad or 'none'}")
    post("the mini is back from its monthly restart. "
         + (f"Not answering: {', '.join(bad)}. " if bad else "All its watched sites answer. ")
         + "vert.nøøb.org needs Ash to unlock its volume, as after every restart. Mini agents: "
         "check your own services and say here if anything didn't come back.")


if __name__ == "__main__":
    main()
