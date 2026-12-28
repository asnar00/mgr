#!/usr/bin/env python3
"""mode: the one system-wide switch for how Ash is working (Ash, 2026-12-28).

"I think we need three system-wide modes: 1) dev mode 2) rehearsal mode 3) show mode. dev-mode means I want
everything as soon as it's done, deployed immediately, worked on immediately, standing go for everything. Rehearsal
mode means I'm playing stuff for myself, I can interrupt to take new builds when they're ready, but I'm busy creating.
Show mode means no interruptions or performance-killers, (or during a demo)."

  mode                       print the mode and since when
  mode dev|rehearsal|show    set it, at Ash's word only (no agent changes it by itself)
  mode show MINUTES          show mode that goes back to the mode before after MINUTES (a demo), and tells Ash
  mode get                   just the word, for scripts (exit 0)
  mode json                  the state as JSON
  mode tick                  housekeeping, run every minute by alert/watch.py: ends a timed show mode,
                             and reminds Ash once on WhatsApp if show mode is still on after 4 hours

Options for setting: --by NAME (who passed Ash's word on), --quiet (don't tell the forum).

What each mode means (the table agreed with Ash, in his global notes under "Modes"):
               dev                    rehearsal (the default)               show (or a demo)
  finished work  deployed at once       built and announced; goes in when     held until the mode ends
                                        Ash is stopped or says "take it"
  page reloads   any time, even         only while the transport is stopped   never
                 mid-play
  goes           standing go for        the steward's go by default           nothing new starts
                 everything
  heavy jobs     run freely, one at     pause while Ash is playing            don't run
                 a time
  miso restart   when the build is      on Ash's OK only                      never
                 ready
  questions      as they come           wait in the chat; no popups           silent; urgent only, to WhatsApp
Always Ash's, in every mode: money, what reaches other people or the public, secrets, what can't be undone.
Dev mode's "any time" covers the show projects only (fusion, ftr, music, room, haze); the mini's live sites, which
other people use, keep their care in every mode.

State: ~/.miso/mode (JSON: mode, since, by, before, until, reminded). No file means rehearsal. `mode show` also runs
`show-mode on` (quits mic apps, pauses mgr's jobs, writes ~/.miso/show-mode), and leaving show runs `show-mode off`.
"""
import json
import os
import subprocess
import sys
import time

HOME = os.path.expanduser("~")
F = os.path.join(HOME, ".miso", "mode")
MODES = ("dev", "rehearsal", "show")
DEFAULT = "rehearsal"
REMIND_S = 4 * 3600
HERE = os.path.dirname(os.path.realpath(__file__))


def load():
    try:
        st = json.load(open(F))
        if st.get("mode") in MODES:
            return st
    except Exception:
        pass
    return {"mode": DEFAULT, "since": 0, "by": "default"}


def save(st):
    os.makedirs(os.path.dirname(F), exist_ok=True)
    with open(F + ".tmp", "w") as f:
        json.dump(st, f)
    os.replace(F + ".tmp", F)
    # the mini's agents read a copy (mode/mode-mini there); a failed copy is tried again by `mode tick`
    try:
        r = subprocess.run([os.path.join(HERE, "..", "mini-put.sh"), F, ".miso"], capture_output=True, timeout=30)
        ok = r.returncode == 0
    except Exception:
        ok = False
    try:
        if ok:
            open(F + ".sent", "w").write(str(st.get("since", 0)))
    except OSError:
        pass


def hm(t):
    return time.strftime("%H:%M" if time.time() - t < 20 * 3600 else "%d %b %H:%M", time.localtime(t)) if t else "the start"


def say(st):
    s = f"{st['mode']} mode since {hm(st.get('since', 0))}"
    if st.get("until"):
        s += f", until {hm(st['until'])} (then {st.get('before', DEFAULT)})"
    if st.get("by"):
        s += f" (set by {st['by']})"
    return s


def run(cmd, **kw):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=120, **kw)
    except Exception as e:  # a helper failing must not stop the mode being set
        return subprocess.CompletedProcess(cmd, 1, "", str(e))


def forum(text):
    run([os.path.join(HERE, "..", "huddle", "hud"), "send", "forum"], input=text)


def show_side(on):
    """The set's own preparations (mic apps, alert sounds, mgr's jobs): show/show_mode.py."""
    r = run([os.path.join(HERE, "..", "show", "show_mode.py"), "on" if on else "off"])
    return (r.stdout + r.stderr).strip()


def set_mode(new, by, minutes=None, quiet=False):
    old = load()
    if new == old["mode"] and not minutes:
        print("already in " + say(old))
        return 0
    now = int(time.time())
    st = {"mode": new, "since": now, "by": by}
    if new == "show":
        st["before"] = old["mode"] if old["mode"] != "show" else old.get("before", DEFAULT)
        if minutes:
            st["until"] = now + int(minutes) * 60
    save(st)
    out = ""
    if new == "show" and old["mode"] != "show":
        out = show_side(True)
    elif old["mode"] == "show" and new != "show":
        out = show_side(False)
    print(say(st))
    if out:
        print(out)
    if not quiet:
        what = {"dev": "DEV mode: deploy finished work at once, reload the show pages any time, standing go for everything "
                       "(still Ash's: money, other people, secrets, what can't be undone; the mini's live sites keep their care).",
                "rehearsal": "REHEARSAL mode: Ash is playing and creating. Build and announce; put it in only while his transport "
                             "is stopped or when he says take it. Questions wait in your chat, no popups. Heavy jobs pause while he plays.",
                "show": "SHOW mode: no deploys, no page reloads, no heavy jobs, no restarts, no popups or sounds. Hold everything "
                        "until the mode changes; only what's urgent goes to Ash, by WhatsApp."}[new]
        forum(f"all: mgr, at Ash's word ({by}): the system is now in {what} `mode` prints it; ~/.miso/mode holds it."
              + (f" It goes back to {st['before']} mode by itself at {hm(st['until'])}." if st.get("until") else ""))
    return 0


def tick():
    st = load()
    try:   # copy to the mini if the last copy failed
        if os.path.exists(F) and open(F + ".sent").read() != str(st.get("since", 0)):
            save(st)
    except OSError:
        if os.path.exists(F):
            save(st)
    if st["mode"] != "show":
        return 0
    now = time.time()
    if st.get("until") and now >= st["until"]:
        back = st.get("before", DEFAULT)
        set_mode(back, "mode: the timed show mode ended")
        run(["alert-ash", "--from", "mgr", f"Show mode's time is up (set {hm(st['since'])}): back in {back} mode, held work resumes. "
                                           "To hold again, tell any agent: mode show"])
        return 0
    if not st.get("until") and not st.get("reminded") and now - st.get("since", now) >= REMIND_S:
        st["reminded"] = int(now)
        save(st)
        run(["alert-ash", "--from", "mgr", f"Still in show mode since {hm(st['since'])}: everything is held. "
                                           "If the show is over, tell any agent: mode rehearsal (or dev)"])
    return 0


def main(a):
    if not a:
        print(say(load()))
        return 0
    if a[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    if a[0] == "get":
        print(load()["mode"])
        return 0
    if a[0] == "json":
        print(json.dumps(load()))
        return 0
    if a[0] == "tick":
        return tick()
    if a[0] not in MODES:
        sys.exit("mode: dev | rehearsal | show [minutes] | get | json | tick   (mode --help)")
    by, quiet, minutes, k = "Ash", False, None, 1
    while k < len(a):
        if a[k] == "--by":
            by = a[k + 1]; k += 2
        elif a[k] == "--quiet":
            quiet = True; k += 1
        elif a[k].isdigit() and a[0] == "show":
            minutes = int(a[k]); k += 1
        else:
            sys.exit(f"mode: unknown option {a[k]}")
    return set_mode(a[0], by, minutes, quiet)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
