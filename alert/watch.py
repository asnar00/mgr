#!/usr/bin/env python3
"""alert/watch.py: text Ash when the mac mini or its sites are down (Ash, 2026-12-14:
"we should consider it being down to be an urgent emergency, and notify me via SMS").

Runs on the laptop (launchd org.mgr.alert, log alert/watch.log). Every minute it checks:
  - ssh: the mini answers (`true` over ssh, BatchMode, 10 s);
  - sites: each public site in SITES answers through the tunnel with a status below 500
    (Cloudflare's 502/530 pages mean the tunnel or the site is down).
A failure counts only if the laptop itself is online (it can reach a well-known site), so
a laptop on a dead network never texts. After DOWN_AFTER failed minutes in a row it texts
Ash what is down and since when, through Messages (SMS if this Mac can send it, else
iMessage), shows a macOS notification, and texts again every REPEAT_S while it stays down;
when everything answers again it texts that too. Ash's number is ~/.secrets/ash-phone
(line 1), never in this repo. State (for the dashboard) is alert/state.json.

  watch.py            run forever
  watch.py --once     one check, printed (no texts)
  watch.py --test     send a test text now (from this shell)
  touch alert/test    the running watcher sends one (the process macOS must let use Messages)
Standard library only.
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOME = Path.home()
STATE = HERE / "state.json"
TEST = HERE / "test"
SITES = {  # name -> address; huddle, msg and nøøb are what people use most
    "irl": "https://irl.xn--nb-lkaa.org/",
    "unseen": "https://unseen.xn--nb-lkaa.org/",
    "huddle": "https://huddle.xn--nb-lkaa.org/",
    "id": "https://id.xn--nb-lkaa.org/healthz",
    "msg": "https://msg.xn--nb-lkaa.org/",
    "nøøb": "https://www.xn--nb-lkaa.org/",
}
ONLINE = ["https://www.apple.com/library/test/success.html", "https://1.1.1.1/"]
EVERY = 60
DOWN_AFTER = 3     # failed checks in a row before texting
REPEAT_S = 30 * 60


def log(msg):
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}", flush=True)


def mini_address():
    m = re.search(r'^MINI=["\']?([^"\'\s]+)', (HOME / ".local/bin/mini").read_text(), re.M)
    return m.group(1) if m else ""


def http_ok(url, timeout=15):
    """(ok, detail): ok if it answered with a status below 500."""
    req = urllib.request.Request(url, headers={"User-Agent": "mgr-alert/1"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return True, str(r.status)
    except urllib.error.HTTPError as e:
        return e.code < 500, str(e.code)
    except Exception as e:
        return False, type(e).__name__


def online():
    return any(http_ok(u, 8)[0] for u in ONLINE)


WAKER = {}         # the mini's listener for its agents (waker/install.sh): up, deaf (it can't reach huddle)
GUARD = {}         # memguard's newest action on the mini, as last read
MEMORY = {}        # the mini's memory as last read: free_pct, swap_used_mb, swap_total_mb
MEM_FREE_MIN, SWAP_MAX = 15, 0.85   # tight: under 15% free, or swap over 85% of what's allotted
DISK_MIN_GB = 5   # the mini's disk filled on 2026-12-24 (ftr's test profiles); say so before it's full


def ssh_ok():
    """((ok, detail) for ssh, (ok, detail) for the mini's free disk space or None): one connection for both.
    The same call reads free memory and swap into MEMORY (see memory_note)."""
    try:
        r = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", mini_address(),
                            "df -k /System/Volumes/Data | tail -1; memory_pressure | tail -1; sysctl -n vm.swapusage; tail -1 ~/memguard/actions.log 2>/dev/null; "
                            "launchctl list org.mgr.waker 2>/dev/null | grep -q '\"PID\"' && echo WAKER_UP || echo WAKER_DOWN; "
                            "test -f ~/.miso/waker-deaf && echo WAKER_DEAF; true"], capture_output=True, text=True, timeout=25)
    except subprocess.TimeoutExpired:
        return (False, "timeout"), None
    if r.returncode != 0:
        return (False, f"exit {r.returncode}"), None
    MEMORY.clear()
    GUARD.clear()
    WAKER.clear()
    WAKER.update(up="WAKER_UP" in r.stdout, deaf="WAKER_DEAF" in r.stdout, seen="WAKER_" in r.stdout)
    for line in r.stdout.splitlines():   # memguard's newest action on the mini, if any (memguard/memguard.py)
        if line.startswith('{"at"'):
            try:
                GUARD.update(json.loads(line))
            except ValueError:
                pass
    try:   # "System-wide memory free percentage: 71%" and "total = 4096.00M  used = 2739.56M  free = …"
        free = re.search(r"free percentage:\s*(\d+)%", r.stdout)
        sw = re.search(r"total = ([\d.]+)M\s+used = ([\d.]+)M", r.stdout)
        if free:
            MEMORY["free_pct"] = int(free.group(1))
        if sw:
            MEMORY["swap_used_mb"], MEMORY["swap_total_mb"] = round(float(sw.group(2))), round(float(sw.group(1)))
    except ValueError:
        pass
    try:
        gb = int(r.stdout.split()[3]) / 1048576
        disk = (gb >= DISK_MIN_GB, f"{gb:.1f} GB free")
    except (IndexError, ValueError):
        disk = None
    return (True, "ok"), disk


def memory_note(st, now):
    """The mini short of memory isn't "down", so it doesn't text Ash: it's kept in the state for the dashboard, and
    after 3 tight minutes mgr is told in the forum (at most once an hour) so the cause is found before Claude Code
    starts stopping agents' listeners there (25 Dec 2026: huddle-ash's all went, and it was deaf for three days)."""
    if WAKER.get("seen"):
        # The mini's one listener (org.mgr.waker) not running, or deaf for 2 minutes by its own word: every agent there
        # is deaf at once, so after 3 minutes mgr hears in the forum and Ash by WhatsApp, at most once an hour.
        w = st.setdefault("waker", {})
        bad = "not running" if not WAKER["up"] else "can't reach huddle" if WAKER["deaf"] else ""
        w.update(up=WAKER["up"], deaf=WAKER["deaf"], at=now, n=(w.get("n", 0) + 1) if bad else 0)
        if bad and w["n"] >= DOWN_AFTER and now - w.get("told", 0) >= 3600:
            w["told"] = now
            here = os.path.dirname(os.path.abspath(__file__))
            try:
                subprocess.run([os.path.join(here, "..", "huddle", "hud"), "send", "forum"], text=True, capture_output=True,
                               input=f"@mgr-ash @miso-ash the mini's listener (org.mgr.waker) {bad}, for 3 minutes: "
                                     "the mini's agents hear nothing until it's back.", timeout=30)
                subprocess.run([os.path.join(here, "alert-ash"), "--from", "mgr",
                                f"The mini's agents can't hear huddle: their listener {bad} (3 minutes). mgr is on it."],
                               capture_output=True, timeout=30)
            except Exception as e:
                log(f"waker note not sent: {e}")
            log(f"mini waker: {bad}")
    if GUARD.get("epoch") and GUARD["epoch"] > st.get("guard_seen", 0):
        # memguard ended rerunnable work to keep huddle and the listeners up: tell the forum, so its owner runs it again
        first = "guard_seen" not in st
        st["guard_seen"] = GUARD["epoch"]
        if not first or now - GUARD["epoch"] < 600:
            where = sorted({e.get("cwd") or "?" for e in GUARD.get("ended", [])})
            text = (f"all: mgr's memguard on the mini ended {len(GUARD.get('ended', []))} test processes at {GUARD.get('at')} "
                    f"(about {GUARD.get('freed_mb')} MB; started from {', '.join(where)[:200]}) because memory was short "
                    f"({GUARD.get('before', {}).get('free_pct')}% free): huddle and the listeners come first there (Ash, 28 Dec). "
                    "Whoever owns that run: run it again later, on the laptop through `heavy run --timing` if you can.")
            try:
                subprocess.run([os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "huddle", "hud"), "send", "forum"],
                               input=text, text=True, capture_output=True, timeout=30)
            except Exception as e:
                log(f"memguard note not sent: {e}")
            log(f"memguard acted on the mini: {GUARD.get('at')}, {GUARD.get('freed_mb')} MB")
    if not MEMORY:
        return
    tight = MEMORY.get("free_pct", 100) < MEM_FREE_MIN or (
        MEMORY.get("swap_total_mb") and MEMORY["swap_used_mb"] / MEMORY["swap_total_mb"] > SWAP_MAX)
    m = st.setdefault("memory", {})
    m.update(MEMORY, at=now, tight=bool(tight), n=(m.get("n", 0) + 1) if tight else 0)
    if tight and m["n"] >= DOWN_AFTER and now - m.get("told", 0) >= 3600:
        m["told"] = now
        text = (f"@mgr-ash the mini is short of memory: {MEMORY.get('free_pct', '?')}% free, swap "
                f"{MEMORY.get('swap_used_mb', '?')} of {MEMORY.get('swap_total_mb', '?')} MB, for 3 minutes. "
                "Look at what's using it before listeners there are stopped.")
        try:
            subprocess.run([os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "huddle", "hud"), "send", "forum"],
                           input=text, text=True, capture_output=True, timeout=30)
        except Exception as e:
            log(f"memory note not sent: {e}")
        log(f"mini memory tight: {MEMORY}")


def check():
    """{name: (ok, detail)} for ssh and each site, or None if the laptop is offline."""
    if not online():
        return None
    ssh, disk = ssh_ok()
    res = {"mini (ssh)": ssh}
    if disk:
        res["mini disk"] = disk
    for name, url in SITES.items():
        ok, detail = http_ok(url)
        if not ok:  # one retry, so a single slow answer isn't a failure
            time.sleep(3)
            ok, detail = http_ok(url)
        res[name] = (ok, detail)
    return res


def phone():
    try:
        return (HOME / ".secrets/ash-phone").read_text().splitlines()[0].strip()
    except (OSError, IndexError):
        return ""


SEND = '''on run argv
  set theText to item 1 of argv
  set theNumber to item 2 of argv
  tell application "Messages"
    try
      set s to 1st account whose service type = SMS and enabled is true
      send theText to participant theNumber of s
      return "sms"
    end try
    set s to 1st account whose service type = iMessage
    send theText to participant theNumber of s
    return "imessage"
  end tell
end run'''


def text_ash(msg):
    """WhatsApp and text Ash; returns how each went (never the number).
    WhatsApp goes through huddle, which runs on the mini, so it reaches Ash only when
    part of the mini is still up (say ssh down but the sites up). The text through
    Messages is the one that works when the whole mini is gone."""
    try:
        w = subprocess.run([os.path.join(os.path.dirname(os.path.abspath(__file__)), "alert-ash"),
                            "--from", "mgr", msg[:400]], capture_output=True, text=True, timeout=30)
        wa = "WhatsApp queued" if w.returncode == 0 else "WhatsApp failed"
    except subprocess.TimeoutExpired:
        wa = "WhatsApp timed out"
    return wa + "; text " + text_messages(msg)


def text_messages(msg):
    """Text Ash through Messages; returns how it went (never the number)."""
    num = phone()
    if not num:
        return "no number (~/.secrets/ash-phone missing)"
    try:
        r = subprocess.run(["osascript", "-e", SEND, msg, num], capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        return "Messages timed out"
    if r.returncode:
        return "failed: " + r.stderr.strip().replace(num, "<number>")[:200]
    return "sent by " + r.stdout.strip()


def notify(msg):
    subprocess.run(["osascript", "-e", f'display notification {json.dumps(msg)} with title "mac mini" sound name "Sosumi"'],
                   capture_output=True, timeout=20)


def load():
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def save(st):
    STATE.write_text(json.dumps(st, indent=1))


def hhmm(t):
    return datetime.fromtimestamp(t).strftime("%H:%M")


def step(st, res, now):
    """Update state from one check; returns a message to send, or None."""
    st["checked"] = now
    if res is None:
        st["laptop_offline"] = True
        return None
    st["laptop_offline"] = False
    st["results"] = {k: {"ok": ok, "detail": d} for k, (ok, d) in res.items()}
    down = [k for k, (ok, _) in res.items() if not ok]
    fails = st.setdefault("fails", {})
    for k in res:
        if k in down:
            f = fails.setdefault(k, {"n": 0, "since": now})
            f["n"] += 1
        else:
            fails.pop(k, None)
    alerting = sorted(k for k, f in fails.items() if f["n"] >= DOWN_AFTER)
    if alerting:
        last = st.get("alerted_at", 0)
        if set(alerting) != set(st.get("alerted", [])) or now - last >= REPEAT_S:
            st["alerted"], st["alerted_at"] = alerting, now
            parts = [f"{k} (since {hhmm(fails[k]['since'])}, {res[k][1]})" for k in alerting]
            return "URGENT from mgr: down on the mac mini: " + "; ".join(parts) + "."
        return None
    if st.get("alerted"):
        was = ", ".join(st["alerted"])
        st["alerted"], st["alerted_at"] = [], 0
        return f"mgr: the mac mini is back: {was} answering again at {hhmm(now)}."
    return None


ROOM = HERE.parent / "room/room"


def room_sync(st, now):
    """Open the laptop agents' fallback room when huddle has been down DOWN_AFTER checks (the mini, or its
    tunnel), telling each laptop agent in its miso terminal; close it when huddle answers, posting the room's
    transcript to the forum (Ash, 2026-12-20: local agents must be able to talk to each other to bring the
    mini back)."""
    import subprocess
    huddle_down = st.get("fails", {}).get("huddle", {}).get("n", 0) >= DOWN_AFTER
    is_open = st.get("room_open", False)
    if huddle_down and not is_open:
        why = "huddle.nøøb.org (on the mini) is unreachable since " + hhmm(st["fails"]["huddle"]["since"])
        first = subprocess.run([str(ROOM), "open", why], capture_output=True, text=True).stdout.strip()
        st["room_open"], st["room_first"] = True, int(first or 1)
        note = (f"[mgr's watcher: the mini is down ({why}); huddles can't be reached. Until it's back, talk to the "
                f"other laptop agents in the local room: `room read`, `room say <your-moniker> <<'EOF' ... EOF`, and "
                f"`room listen` as a background command. mgr is steward there. Don't retry huddle in a tight loop.]")
        told = []
        try:
            sys.path.insert(0, str(HERE.parent / "miso"))
            sys.path.insert(0, str(HERE.parent / "brief"))
            import newapp
            import morning
            for pr in newapp.state().get("projects", []):
                if pr.get("host"):  # the mini's own agents are down with it
                    continue
                morning.ws_send({"t": "pty_write", "project": pr["name"], "data": note})
                time.sleep(0.5)
                morning.ws_send({"t": "pty_write", "project": pr["name"], "data": "\r"})
                told.append(pr["name"])
        except Exception as e:
            log(f"room: couldn't tell the agents: {e}")
        log(f"room opened ({why}); told {', '.join(told) or 'nobody'}")
    elif is_open and not st.get("fails", {}).get("huddle"):
        last = subprocess.run([str(ROOM), "close"], capture_output=True, text=True).stdout.strip()
        st["room_open"] = False
        text = subprocess.run([str(ROOM), "read", str(st.get("room_first", 1) - 1)], capture_output=True, text=True).stdout
        if text.strip():
            body = "mgr-ash: the mini was down; this is what the laptop agents said in the local room meanwhile.\n\n" + text
            r = subprocess.run([str(HERE.parent / "huddle/hud"), "send", "forum"], input=body[:60000],
                               capture_output=True, text=True)
            log(f"room closed (#{last}); transcript to the forum: {r.stdout.strip()[:80]}")
        else:
            log(f"room closed (#{last})")


def main():
    if "--test" in sys.argv:
        print(text_ash("mgr: test text from the mac mini watcher. If you got this, alerts will reach you."))
        return
    if "--once" in sys.argv:
        res = check()
        print("laptop offline" if res is None else json.dumps(res, indent=1, ensure_ascii=False))
        return
    log("watching the mini")
    while True:
        st = load()
        now = time.time()
        if TEST.exists():  # `touch alert/test`: a test text from this process, the one macOS must allow
            TEST.unlink()
            how = text_ash("mgr: test text from the mac mini watcher. If you got this, alerts will reach you.")
            st["last_text"] = {"at": now, "text": "test", "result": how}
            log(f"test text [{how}]")
        try:   # the system-wide mode's housekeeping, each minute (a timed show mode ending, the 4-hour reminder,
            # a failed copy to the mini): mode/mode.py
            subprocess.run([os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "mode", "mode.py"), "tick"],
                           capture_output=True, timeout=180)
        except Exception:
            pass
        try:
            res = check()
        except Exception as e:  # never die on a bad check
            log(f"check failed: {e}")
            res = {}
        try:
            if res:
                memory_note(st, now)
        except Exception as e:
            log(f"memory note failed: {e}")
        msg = step(st, res, now) if res != {} else None
        if res is None and not st.get("_offline_logged"):
            log("laptop offline; not checking")
        st["_offline_logged"] = res is None
        if res:
            bad = [k for k, (ok, _) in res.items() if not ok]
            if bad:
                log("failing: " + ", ".join(f"{k} {res[k][1]}" for k in bad))
        try:
            room_sync(st, now)
        except Exception as e:
            log(f"room: {e}")
        if msg:
            how = text_ash(msg)
            st["last_text"] = {"at": now, "text": msg, "result": how}
            log(f"text: {msg} [{how}]")
            notify(msg)
        save(st)
        time.sleep(max(5, EVERY - (time.time() - now)))


if __name__ == "__main__":
    main()
