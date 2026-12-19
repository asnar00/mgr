#!/usr/bin/env python3
"""Meeting reminders (Ash, 2026-12-18, through msg-ash): "when a meeting comes due
(say 2 minutes before), I'd like mgr to pop up a dialog regardless of what's
happening, with a reminder, brief, and a clickable link to join the meeting",
"oh and make a "ding" noise".

Launchd agent org.mgr.meetings runs this as a loop. Every POLL seconds it asks
msg (GET http://localhost:8710/api/due?within=300, read-only, localhost only)
for coming meetings. For each one starting within LEAD seconds (or started at
most 2 minutes ago, e.g. after the Mac woke) that hasn't popped yet (by
id+start, in meetings/state.json), it dings and shows a dialog in front of
everything: title, time, place, who, the brief, and a Join button when there's a
call link. Join opens the link in a new tab of mgr's project in miso and brings
miso to the front (else Ash's default browser).

Show mode (~/.miso/show-mode, during a set): no dialog and no ding (the ding
would go out through the soundcard to the room), only a silent notification.

  remind.py            the loop (what launchd runs)
  remind.py --check    print what's coming and what would pop, change nothing
  remind.py --test     pop a test dialog now (with ding), 20 s, then gone
Log: meetings/remind.log.
"""
import json, os, subprocess, sys, time, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "state.json")
DUE = "http://localhost:8710/api/due?within=300"
LEAD = 120          # pop this long before the start
LATE = 120          # still pop if it started at most this long ago
POLL = 20
DING = "/System/Library/Sounds/Glass.aiff"
SHOW_FLAG = os.path.expanduser("~/.miso/show-mode")
MISO = "http://127.0.0.1:" + os.environ.get("MISO_PORT", "8720")


def log(msg):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, flush=True)


def load_state():
    try:
        return json.load(open(STATE))
    except Exception:
        return {}


def save_state(st):
    now = time.time()
    st = {k: v for k, v in st.items() if v > now - 86400}  # forget after a day
    with open(STATE + ".tmp", "w") as f:
        json.dump(st, f)
    os.replace(STATE + ".tmp", STATE)


def due():
    with urllib.request.urlopen(DUE, timeout=5) as r:
        return json.load(r)


def key(m):
    return f"{m['id']}@{m['start']}"


def osa_str(s):
    return json.dumps(s or "")  # a JSON string is a valid AppleScript string (with \" escapes)


def dialog_text(m):
    lines = [f"{m.get('time', '')}  {m.get('title', '')}"]
    if m.get("location"):
        lines.append(m["location"])
    if m.get("with"):
        lines.append("With " + ", ".join(m["with"]))
    if m.get("brief"):
        lines += ["", m["brief"]]
    if m.get("join"):
        lines += ["", m["join"]]
    return "\n".join(lines)


def join(url):
    """Open the call in a new tab of mgr's project in miso, bring miso forward."""
    try:
        q = urllib.parse.urlencode({"project": "mgr", "url": url})
        urllib.request.urlopen(f"{MISO}/open?{q}", timeout=3).read()
        urllib.request.urlopen(f"{MISO}/project?name=mgr", timeout=3).read()
        subprocess.run(["open", "-a", "miso"], timeout=10)
        log(f"joined in miso: {url}")
    except Exception as e:
        log(f"miso didn't take it ({e}); opening in the default browser")
        subprocess.run(["open", url], timeout=10)


def popup(m, give_up=900):
    """Runs in its own process (the dialog waits for Ash)."""
    subprocess.Popen(["afplay", DING])
    mins = max(0, round((m["start"] - time.time()) / 60))
    title = "Meeting now" if mins == 0 else f"Meeting in {mins} min"
    buttons = '{"Dismiss", "Join"}' if m.get("join") else '{"OK"}'
    default = '"Join"' if m.get("join") else '"OK"'
    script = (f'tell me to activate\n'
              f'display dialog {osa_str(dialog_text(m))} with title {osa_str(title)} '
              f'buttons {buttons} default button {default} with icon note giving up after {give_up}')
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    out = r.stdout.strip()
    log(f"dialog for {m.get('title')!r}: {out or r.stderr.strip()}")
    if "button returned:Join" in out and "gave up:true" not in out:
        join(m["join"])


def silent_note(m):
    text = f"{m.get('time', '')} {m.get('title', '')}" + (" (link in mgr's log)" if m.get("join") else "")
    subprocess.run(["osascript", "-e",
                    f'display notification {osa_str(text)} with title "Meeting soon (show mode: no dialog)"'])


def pass_once(st, dry=False):
    d = due()
    now = d.get("now", time.time())
    for m in d.get("meetings", []):
        k = key(m)
        left = m["start"] - now
        pop = -LATE <= left <= LEAD and k not in st
        if dry:
            print(f"{m.get('time')} {m.get('title')!r} in {left/60:.1f} min"
                  f"{' -> would pop' if pop else ''}{' (popped)' if k in st else ''}")
            continue
        if not pop:
            continue
        st[k] = m["start"]
        save_state(st)
        if os.path.exists(SHOW_FLAG):
            log(f"show mode: silent note only for {m.get('title')!r} {m.get('join', '')}")
            silent_note(m)
        else:
            log(f"popping {m.get('title')!r} (starts in {left:.0f} s)")
            subprocess.Popen([sys.executable, os.path.abspath(__file__), "--popup", json.dumps(m)],
                             start_new_session=True, stdout=sys.stdout, stderr=sys.stderr)


def main():
    a = sys.argv[1:]
    if a[:1] == ["--popup"]:
        return popup(json.loads(a[1]))
    if a[:1] == ["--check"]:
        return pass_once(load_state(), dry=True)
    if a[:1] == ["--test"]:
        return popup({"id": "test", "start": time.time() + 120, "time": time.strftime("%H:%M"),
                      "title": "Test reminder from mgr", "location": "", "with": [],
                      "brief": "This is what a meeting reminder looks like. It closes by itself in 20 seconds.",
                      "join": ""}, give_up=20)
    log("meeting reminders started")
    st = load_state()
    while True:
        try:
            pass_once(st)
        except Exception as e:
            log(f"msg's feed: {e}")
        time.sleep(POLL)


if __name__ == "__main__":
    main()
