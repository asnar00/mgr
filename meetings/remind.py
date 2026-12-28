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

Joining by itself (Ash, 2026-12-28: "join muted with camera off"): a Google Meet that Ash has accepted (msg's feed
says `accepted` or `organiser`) is joined in mgr's pane in miso about a minute before it starts, with the
microphone and camera turned off first: Join is pressed only once the page shows both off. The dialog says so and
offers "Don't join" and "Join now"; left alone, it joins. Never in show mode, never while another Meet call is open
in mgr's pane, never a meeting he hasn't said yes to, and never anything but Meet: those keep the dialog as it was.
If the page can't be made to show both off, it is left on the pre-join screen for him and the log says why.
`~/.miso/meetings-autojoin-off` (any content) switches it off.

Show mode (~/.miso/show-mode, during a set): no dialog and no ding (the ding
would go out through the soundcard to the room), only a silent notification.

  remind.py            the loop (what launchd runs)
  remind.py --check    print what's coming and what would pop, change nothing
  remind.py --test     pop a test dialog now (with ding), 20 s, then gone
  remind.py --join URL join that Meet now, muted with the camera off (what the dialog runs); prints what happened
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


JOIN_LEAD = 60      # join by itself this long before the start
AUTO_OFF = os.path.expanduser("~/.miso/meetings-autojoin-off")
MEET = r"https://meet\.google\.com/[a-z]{3}-[a-z]{4}-[a-z]{3}"
TAB_ENV = dict(os.environ, MISO_PROJECT="mgr", MISO_API=MISO, PATH=os.path.expanduser("~/.local/bin") + ":/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin")


def tab(*args, timeout=40):
    r = subprocess.run(["miso-tab", *args], capture_output=True, text=True, timeout=timeout, env=TAB_ENV)
    return (r.stdout + r.stderr).strip()


def meet_tabs():
    """{tab id: url} for mgr's tabs that are on a Meet call or its pre-join page."""
    import re
    out, cur = {}, None
    for line in tab("list").splitlines():
        m = re.match(r"tab (\d+)", line)
        if m:
            cur = m.group(1)
        u = re.search(MEET, line)
        if u and cur:
            out[cur] = u.group(0)
    return out


def may_autojoin(m):
    """'' if this meeting may be joined by itself, else why not."""
    import re
    for u in m.get("joins") or []:   # msg gives every link, in order: take the Meet one
        if re.match(MEET, u or ""):
            m["join"] = u
            break
    if os.path.exists(AUTO_OFF):
        return "switched off"
    if not re.match(MEET, m.get("join") or ""):
        return "not a Google Meet"
    if not (m.get("accepted") is True or m.get("organiser") is True):
        return "Ash hasn't said yes to it (or msg's feed doesn't say)"
    try:
        mode = subprocess.run([os.path.join(HERE, "..", "mode", "mode.py"), "get"], capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception:
        mode = ""
    if mode == "show" or os.path.exists(SHOW_FLAG):
        return "show mode"
    try:
        if meet_tabs():
            return "a Meet call is already open in mgr's pane"
    except Exception as e:
        return f"miso's tabs can't be read ({e})"
    return ""


def autojoin(url):
    """Open the Meet in mgr's pane, turn the microphone and camera off, and press Join only once the page shows both
    off. Returns (joined, what happened). Nothing is pressed more than twice: a call page isn't one to fight."""
    import re
    before = set(meet_tabs())
    q = urllib.parse.urlencode({"project": "mgr", "url": url})
    urllib.request.urlopen(f"{MISO}/open?{q}", timeout=5).read()
    t = None
    for _ in range(15):
        time.sleep(1)
        new = [k for k, u in meet_tabs().items() if k not in before and u == re.match(MEET, url).group(0)]
        if new:
            t = new[0]
            break
    if not t:
        return False, "the tab didn't open on the meeting"
    page = ""
    for _ in range(20):   # wait for the pre-join controls
        page = tab("read", t)
        if re.search(r"Turn o(n|ff) microphone", page) and re.search(r"Turn o(n|ff) camera", page):
            break
        time.sleep(1.5)
    else:
        return False, f"tab {t}: the microphone and camera buttons never appeared"
    for what in ("microphone", "camera"):
        for _ in range(2):
            if f"Turn on {what}" in page:
                break
            tab("click", t, f"Turn off {what}")
            time.sleep(1.5)
            page = tab("read", t)
    if "Turn on microphone" not in page or "Turn on camera" not in page:
        return False, f"tab {t}: couldn't confirm both off; left on the page for Ash"
    if "Leave call" in page:
        return True, f"tab {t}: already in the call; microphone and camera now off"
    for label in ("Join now", "Ask to join", "Join anyway"):
        if f"'{label}'" in page:
            tab("click", t, label)
            time.sleep(4)
            page = tab("read", t)
            ok = "Turn on microphone" in page and "Turn on camera" in page
            return True, f"tab {t}: pressed {label}; microphone and camera {'off' if ok else 'NOT confirmed off after joining'}"
    return False, f"tab {t}: both off, but no Join button found; left on the page for Ash"


def popup(m, give_up=900):
    """Runs in its own process (the dialog waits for Ash)."""
    subprocess.Popen(["afplay", DING])
    mins = max(0, round((m["start"] - time.time()) / 60))
    title = "Meeting now" if mins == 0 else f"Meeting in {mins} min"
    why_not = may_autojoin(m) if m.get("join") and give_up == 900 else "a test"
    if not why_not:
        return popup_auto(m, title)
    if m.get("join"):
        log(f"not joining {m.get('title')!r} by itself: {why_not}")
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


def popup_auto(m, title):
    """The dialog for a meeting that joins itself: left alone until a minute before the start, it joins."""
    wait = max(5, int(m["start"] - time.time() - JOIN_LEAD))
    text = dialog_text(m) + "\n\nJoining by itself in miso, muted with the camera off" + (f", in {wait} s." if wait > 5 else ".")
    script = (f'tell me to activate\n'
              f'display dialog {osa_str(text)} with title {osa_str(title)} '
              f'buttons {{"Don\'t join", "Join now"}} default button "Join now" with icon note giving up after {wait}')
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    out = r.stdout.strip()
    log(f"dialog for {m.get('title')!r}: {out or r.stderr.strip()}")
    if "Don't join" in out:
        return
    why_not = may_autojoin(m)   # again: the mode or his tabs may have changed while the dialog was up
    if why_not:
        log(f"not joining {m.get('title')!r} after all: {why_not}")
        return join(m["join"]) if "Join now" in out else None
    try:
        ok, what = autojoin(m["join"])
    except Exception as e:
        ok, what = False, f"failed: {e}"
    log(f"joining {m.get('title')!r} by itself: {what}")
    subprocess.run(["open", "-a", "miso"], timeout=10)
    try:
        urllib.request.urlopen(f"{MISO}/project?name=mgr", timeout=3).read()
    except Exception:
        pass
    note = "Joined, muted, camera off" if ok else "Couldn't join by itself: " + what
    subprocess.run(["osascript", "-e", f'display notification {osa_str(note)} with title {osa_str(m.get("title", "Meeting"))}'])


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
    if a[:1] == ["--join"]:
        print(autojoin(a[1]))
        return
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
