"""Chrome windows for miso chats: one window per chat, docked to the right of
the iTerm2 miso window. Switching chat tabs raises that chat's window without
taking keyboard focus from iTerm2. Driven with AppleScript (osascript)."""

import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
IDS = HERE / "chrome.json"  # {chat name: Chrome window id}
CHAT_FRACTION = 0.25        # the iTerm2 miso window gets the left quarter


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def osa(script, lang="AppleScript"):
    r = subprocess.run(["osascript", "-l", lang, "-e", script],
                       capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        log(f"osascript: {r.stderr.strip()}")
    return r.stdout.strip()


def q(s):
    """Quote a string for AppleScript."""
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


# ---------- geometry ----------

def workspace():
    """The main screen's usable area (minus menu bar and Dock), in Cocoa
    coordinates (origin bottom-left), plus the full screen height."""
    out = osa('ObjC.import("AppKit"); var s = $.NSScreen.screens.objectAtIndex(0);'
              'var f = s.frame, v = s.visibleFrame;'
              'JSON.stringify([v.origin.x, v.origin.y, v.size.width, v.size.height, f.size.height])',
              lang="JavaScript")
    x, y, w, h, screen_h = json.loads(out)
    return x, y, w, h, screen_h


def iterm_frame():
    """(x, y, w, h) for the iTerm2 miso window, Cocoa coordinates."""
    x, y, w, h, _ = workspace()
    return x, y, int(w * CHAT_FRACTION), h


def chrome_bounds():
    """AppleScript bounds {left, top, right, bottom} (origin top-left) for chat windows."""
    x, y, w, h, screen_h = workspace()
    left = int(x + w * CHAT_FRACTION)
    top = int(screen_h - (y + h))
    return f"{{{left}, {top}, {int(x + w)}, {int(top + h)}}}"


# ---------- window ids ----------

def _load():
    try:
        return json.loads(IDS.read_text())
    except Exception:
        return {}


def _save(ids):
    tmp = IDS.with_suffix(".tmp")
    tmp.write_text(json.dumps(ids, indent=2, ensure_ascii=False))
    tmp.replace(IDS)


def window_for(chat):
    """The chat's Chrome window id, if that window still exists."""
    wid = _load().get(chat)
    if wid and osa(f'tell application "Google Chrome" to exists window id {wid}') == "true":
        return wid
    return None


# ---------- actions ----------

def open_window(chat, urls):
    """A new Chrome window for chat, with one tab per URL, docked on the right.
    Creating a window activates Chrome, so hand focus back to iTerm2."""
    urls = [u for u in urls if u] or ["chrome://newtab/"]
    tabs = "\n".join(f"    make new tab at end of tabs of w with properties {{URL:{q(u)}}}"
                     for u in urls[1:])
    wid = osa(f'''tell application "Google Chrome"
    set w to make new window
    set URL of active tab of w to {q(urls[0])}
{tabs}
    set active tab index of w to 1
    set bounds of w to {chrome_bounds()}
    return id of w
end tell''')
    osa('tell application "iTerm2" to activate')
    if wid:
        ids = _load()
        ids[chat] = wid
        _save(ids)
    return wid


def ensure_window(chat, urls):
    return window_for(chat) or open_window(chat, urls)


def raise_window(wid):
    """Bring a chat's window to the front of Chrome's windows and put it back in
    its dock position, without activating Chrome."""
    osa(f'''tell application "Google Chrome"
    set index of window id {wid} to 1
    set bounds of window id {wid} to {chrome_bounds()}
end tell''')


def show(wid, n, url):
    """Load url in tab n of the window (a new tab if it has fewer) and select it."""
    osa(f'''tell application "Google Chrome"
    set w to window id {wid}
    if (count of tabs of w) >= {n} then
        set URL of tab {n} of w to {q(url)}
        set active tab index of w to {n}
    else
        make new tab at end of tabs of w with properties {{URL:{q(url)}}}
        set active tab index of w to (count of tabs of w)
    end if
end tell''')


def close_window(chat):
    wid = window_for(chat)
    if wid:
        osa(f'tell application "Google Chrome" to close window id {wid}')
    ids = _load()
    ids.pop(chat, None)
    _save(ids)
