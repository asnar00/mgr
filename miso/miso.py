"""miso — an iTerm2 layout for agent chats: chat on the left, web pages on the right.

  miso
      Restore the miso as it was: every chat that was open, in order, with
      its pages, the same tab selected, and the window size and dividers
      where they were. The watcher saves the layout as
      it changes (closing the whole window keeps the last layout). Local
      chats resume their last conversation (claude --continue); mini chats
      reattach to their running dtach session.
  miso <project> [URL ...] [--chrome]
      Switch to the chat tab for <project>, or open one: the chat in the left
      quarter, one iTerm2 (WebKit) browser pane per URL on the right
      (stacked). --chrome gives the chat a docked Chrome window instead (the
      miso window then shrinks to the left quarter of the screen). If
      ~/projects/<project> exists on this Mac the chat runs here; otherwise it
      runs on the mac mini (~/projects/<project> or ~/<project> there) in a
      persistent dtach session that survives SSH drops and sleep. Either way
      it runs `claude install` and then `claude --model claude-opus-5-5 --dangerously-skip-permissions`.
  miso adopt <name> [URL ...]
      Turn the tab you run it in into the miso chat <name> (e.g. a claude
      session that's already running), and move it into the miso window.
  miso gather
      Bring miso tabs that were dragged out into their own windows back into
      the miso window, in their saved order.
  miso status [chat]
      What each of the chat's browser panes holds now, as JSON: address, title,
      how long it has been loaded, whether the page answers (no answer in 5 s:
      crashed or hung), and the last load miso made. Every load is also logged
      to miso/nav.log. For a project in the native miso app (its daemon answering,
      or the boot opt-in on), its tabs from the app instead: url, title, loading,
      selected, and the project's agent status.
  miso close <chat> <n>
      Close the chat's browser pane n (2 or more) for good and forget its page.
  miso full <chat> / miso unfull <chat>
      Pane 1 fills the screen (window fullscreen, chat column shrunk to 2), and back.
  miso gpu [clear | --json]
      After a GPU "progress timeout" reset this boot, miso holds every GPU-heavy
      page and refuses to load one until the next boot: a fresh WebGPU page soon
      after such a reset froze the Mac. `miso gpu` shows the state; `clear`
      lifts it (at your own risk). `--json` prints it in a fixed shape for other
      programs (the native app's misod): {"tainted", "reasons", "recoveries",
      "resets", "since"}.
  miso heavy <chat> on|off
      Pages keep running while their tab is hidden, but at most one GPU-heavy
      chat's pages are live at a time (two WebGPU pages running at once can
      hang the GPU and freeze the Mac). A GPU-heavy chat takes the GPU when
      its agent runs `show`, or when you switch to its tab; the other one is
      paused, and reloads when you switch to it. A `show` into a hidden chat
      while another GPU-heavy chat is in view waits until you leave that tab.
      Every chat counts as GPU-heavy unless exempted: `off` exempts one, `on`
      removes the exemption. (`miso pause` is the old name.)
  miso runner <chat> [off]
      A chat's runner window: a separate iTerm2 window with one browser
      session, kept behind the miso window, sized to the screen. WebKit stops
      drawing a page in a hidden tab, but not one in a covered window, so a
      chat can keep GPU test runs going while Ash is on other tabs. The agent
      uses it with `show --runner <url>` (and `show --runner blank`); it is the
      chat's GPU-heavy page like any other (one at a time, taint, holds), so
      loading it pauses the chat's own panes and vice versa. `miso runner <chat>`
      shows its state; `off` closes the window.
  miso migrate webkit|chrome
      Switch every open miso chat to iTerm2 browser panes or Chrome windows.
  miso watch
      Run the watcher in the foreground. It makes `show <url>` work: when a
      session sets the user variable `deskshow`, the URL is loaded into that
      chat's Chrome tab (or browser pane). It also raises a chat's Chrome
      window when you switch to its tab. `miso <project>` starts the watcher if needed.

Each chat is one tab, so switching tabs switches chats and keeps each one
where you left it.
"""

import argparse
import asyncio
import fcntl
import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

import iterm2

import chrome
import newapp  # the native miso app that is replacing this layout (see newapp.py)

HERE = Path(__file__).resolve().parent
BROWSER_PROFILE = "Desk Browser"  # the iTerm2 profile's name, from before the rename
WINDOW_TITLE = "miso"
CHAT_FRACTION = 0.25
PIDFILE = HERE / ".watch.pid"
LOGFILE = HERE / "watch.log"
MINI = Path.home() / ".local/bin/mini"
LOCKFILE = HERE / ".watch.lock"
LAUNCH_LABEL = "org.mgr.miso-watch"
LAUNCH_PLIST = Path.home() / "Library/LaunchAgents" / f"{LAUNCH_LABEL}.plist"
STATE = HERE / "state.json"  # {chat name: {pane number: last url}}
RESTORING = HERE / ".restoring"  # present while `miso` restores; the watcher then doesn't save geometry
SETTINGS = HERE / "settings.json"  # {"keep_live": [chats that aren't GPU-heavy]}
SESSION = HERE / "session.json"  # chats in tab order, selected chat, window frame, chat widths


def load_state():
    try:
        return json.loads(STATE.read_text())
    except Exception:
        return {}


def real_url(url):
    """A page worth saving or reloading: http(s) with a real host (not about:blank,
    nor "https://about:blank", which an agent's `show about:blank` once produced)."""
    m = re.match(r"https?://([^/:?#]+)", url or "")
    return bool(m) and m.group(1) not in ("about", "blank")


def remember(chat_name, pane, url):
    """Record the last page shown in a chat's pane, so reopening the chat restores it."""
    if not chat_name or not real_url(url):
        return
    state = load_state()
    state.setdefault(chat_name, {})[str(pane)] = url
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False))
    tmp.replace(STATE)


def saved_urls(chat_name):
    panes = load_state().get(chat_name, {})
    return [panes[k] for k in sorted(panes, key=int)]


async def var(session, name):
    """A session variable, or None if the session has gone away."""
    try:
        return await session.async_get_variable(name)
    except Exception:
        return None


FULL = HERE / ".full"  # a chat is in `miso full`: don't save its fullscreen geometry


def restoring():
    try:
        import time
        return time.time() - RESTORING.stat().st_mtime < 120
    except FileNotFoundError:
        return False


async def desk_layout(app):
    """(chat names in tab order, selected chat name) for the miso window."""
    for w in app.terminal_windows:
        names, selected = [], None
        for t in w.tabs:
            for s in t.sessions:
                n = await var(s, "user.deskchat")
                if n:
                    names.append(n)
                    if t is w.current_tab:
                        selected = n
        if names:
            return names, selected
    return [], None


async def desk_geometry(app):
    """Window frame, fullscreen flag, and each chat's width in columns (where
    the divider is), for the miso window."""
    found = await find_chat(app)
    if not found:
        return None
    window = found[0]
    f = await window.async_get_frame()
    widths = {}
    for t in window.tabs:
        chat = await desk_chat_session(t)
        if chat and len(t.sessions) > 1:
            widths[await var(chat, "user.deskchat")] = chat.grid_size.width
    return {"frame": [f.origin.x, f.origin.y, f.size.width, f.size.height],
            "fullscreen": await window.async_get_fullscreen(),
            "widths": widths}


def save_session(names, selected, geometry=None):
    # Never save an empty miso: closing the window should leave the last
    # layout in place for `miso` to restore.
    if not names:
        return
    old = load_session()
    data = {"chats": names, "selected": selected}
    if restoring():
        return  # a restore is building the miso; its sizes are temporary
    if FULL.exists():
        geometry = None  # `miso full`: keep the chat order, not the fullscreen sizes
    if geometry:
        # Keep widths of chats that are open but momentarily unmeasured.
        geometry["widths"] = {**{k: v for k, v in old.get("widths", {}).items() if k in names},
                              **geometry["widths"]}
        data.update(geometry)
    else:
        data.update({k: old[k] for k in ("frame", "fullscreen", "widths") if k in old})
    if old == data:
        return
    tmp = SESSION.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False))
    tmp.replace(SESSION)


def load_session():
    try:
        return json.loads(SESSION.read_text())
    except Exception:
        return {"chats": [], "selected": None}


def load_settings():
    try:
        return json.loads(SETTINGS.read_text())
    except Exception:
        return {}


def keep_live():
    return set(load_settings().get("keep_live", []))


def gpu_heavy(name):
    """Every miso chat counts as GPU-heavy unless exempted: at most one
    GPU-heavy chat's pages run at a time. Two WebGPU pages running at once hung
    the GPU and froze the Mac (2026-12-03), so heavy is the default: new
    projects are covered without anyone remembering to turn it on."""
    return bool(name) and name not in keep_live()


def set_pause(name, on):
    settings = load_settings()
    names = set(settings.get("keep_live", []))
    (names.discard if on else names.add)(name)
    settings["keep_live"] = sorted(names)
    settings.pop("pause_hidden", None)
    SETTINGS.write_text(json.dumps(settings, indent=2, ensure_ascii=False))


def log(*a):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, file=sys.stderr, flush=True)


NAVLOG = HERE / "nav.log"  # one JSON line per page a miso pane is told to load


def log_nav(chat, pane, url, via):
    with NAVLOG.open("a") as f:
        f.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "chat": chat,
                            "pane": pane if pane == "runner" else int(pane), "url": url, "via": via}) + "\n")


# ---------- layout helpers ----------

async def browser_panes(tab):
    """Browser sessions in a tab, ordered by their miso pane number."""
    panes = []
    for s in tab.sessions:
        n = await s.async_get_variable("user.deskpane")
        if n:
            panes.append((int(n), s))
    return [s for _, s in sorted(panes, key=lambda p: p[0])]


async def add_browser(chat, tab, url):
    """Add a browser pane to the right of the chat (stacked under existing ones)."""
    existing = await browser_panes(tab)
    if existing:
        new = await existing[-1].async_split_pane(vertical=False, profile=BROWSER_PROFILE)
    else:
        new = await chat.async_split_pane(vertical=True, profile=BROWSER_PROFILE)
    await new.async_set_variable("user.deskpane", str(len(existing) + 1))
    if url:
        await new.async_load_url(url)
    return new


async def set_divider(chat, tab, cols):
    """Move the divider so the chat is cols columns wide, keeping the window
    the same size. Tab.async_update_layout resizes the window to fit every
    pane's preferred size, so the browser panes must shrink or grow by what
    the chat gains or loses. Browser panes measure width in points, the chat
    in columns, so convert using the chat's column width in points."""
    panes = await browser_panes(tab)
    if not panes:
        return
    window = tab.window if hasattr(tab, "window") else None
    c = chat.grid_size.width
    b = panes[0].grid_size.width
    if window is None:
        app = await iterm2.async_get_app(chat.connection)
        window = app.get_window_for_tab(tab.tab_id)
    frame = await window.async_get_frame()
    point_per_col = (frame.size.width - 10 - b) / max(c, 1)
    new_b = int(round(b + point_per_col * (c - cols)))
    chat.preferred_size = iterm2.Size(int(cols), chat.grid_size.height)
    for p in panes:
        p.preferred_size = iterm2.Size(max(100, new_b), p.grid_size.height)
    await tab.async_update_layout()


async def size_chat(chat, tab, total_cols):
    """Make the chat CHAT_FRACTION of the tab's width (total_cols columns wide
    when the chat had the whole tab)."""
    await set_divider(chat, tab, max(40, int(total_cols * CHAT_FRACTION)))


# ---------- Chrome mode ----------

async def browser_of(session):
    """'chrome' (a docked Chrome window per chat) or 'webkit' (iTerm2 panes)."""
    return await session.async_get_variable("user.deskbrowser") or "webkit"


async def dock(window):
    """Put the miso window in the left quarter of the screen, beside the Chrome windows."""
    x, y, w, h = await asyncio.to_thread(chrome.iterm_frame)
    if await window.async_get_fullscreen():
        await window.async_set_fullscreen(False)
        await asyncio.sleep(1)
    await window.async_set_frame(iterm2.Frame(iterm2.Point(x, y), iterm2.Size(w, h)))


async def chrome_front(name, urls=()):
    """Make sure chat name has its Chrome window, bring it forward, load urls."""
    wid = await asyncio.to_thread(chrome.ensure_window, name, list(urls) or saved_urls(name))
    if not wid:
        return None
    await asyncio.to_thread(chrome.raise_window, wid)
    return wid


# ---------- miso <project> ----------

CLAUDE_CMD = ("claude install; claude --model claude-opus-5-5 --continue --dangerously-skip-permissions"
              " || claude --model claude-opus-5-5 --dangerously-skip-permissions; exec zsh -l")


PROMPTS = HERE / "prompts"  # one-shot prompts, read (and deleted) by claude-start
PROMPTS_READY = HERE.parent / "restart/prompts.ready"  # touched once this boot's prompts are written
BOOT_HOLD = False  # set by `miso --boot`: don't reload GPU-heavy pages after a restart


def boot_time():
    return int(re.search(r"sec = (\d+)", subprocess.run(["/usr/sbin/sysctl", "-n", "kern.boottime"],
                         capture_output=True, text=True).stdout).group(1))


HELD_BOOT = HERE / ".held-boot"  # the boot whose GPU-heavy pages have been held (once per boot)


def hold_due():
    """True right after a boot until the pages have been held once for it, so
    restarting the watcher later never blanks a page an agent has loaded since."""
    if time.time() - boot_time() > 15 * 60:
        return False
    try:
        return int(HELD_BOOT.read_text()) != boot_time()
    except Exception:
        return True


def mark_held():
    HELD_BOOT.write_text(str(boot_time()))


def prompts_written():
    return PROMPTS_READY.exists() and PROMPTS_READY.stat().st_mtime >= boot_time()


def write_prompts():
    """After a restart: leave each local chat a one-shot prompt (picked up by
    claude-start, whether miso or iTerm2's own window restore starts the tab)."""
    report = HERE.parent / "restart/report.md"
    first = report.read_text().splitlines()[0] if report.exists() else ""
    why = " unexpectedly (a crash or forced restart)" if first.startswith("abnormal") else " (a normal restart)"
    PROMPTS.mkdir(exist_ok=True)
    def prompt(name, project, heavy):
        held = (" Your browser pane was NOT reloaded (GPU-heavy pages can crash the Mac again): it shows a "
                "marker page or nothing. Load the page yourself with `show <url>` once it's safe."
                if heavy else "")
        text = (HOOK_PROMPT if (project / ".mgr/onboot").exists() else BOOT_PROMPT).format(why=why, held=held)
        return text + (MGR_PROMPT if name == "mgr" else "")
    # Projects that have moved to the native app (boot opt-in on, and in its
    # state) get theirs in $MISO_HOME/prompts/<name> for misod to type into the
    # project's terminal, not here (see newapp.py).
    moved = newapp.projects() if newapp.boot_enabled() else {}
    for name in load_session()["chats"]:
        project = Path.home() / "projects" / name
        if name in moved or not project.is_dir():
            continue
        (PROMPTS / name).write_text(prompt(name, project, gpu_heavy(name)))
    if moved:
        d = newapp.prompts_dir()
        d.mkdir(parents=True, exist_ok=True)
        for name, p in moved.items():
            project = Path(p.get("path") or Path.home() / "projects" / name)
            if p.get("host") or not project.is_dir():
                continue  # remote projects: no restart prompt (as with mini chats)
            heavy = p["heavy"] if isinstance(p.get("heavy"), bool) else gpu_heavy(name)
            (d / name).write_text(prompt(name, project, heavy))
        (d / "ready").touch()
    PROMPTS_READY.touch()


async def wait_for_dashboard(seconds=60):
    """The held and paused pages are served by the dashboard; at boot it may not be up yet."""
    import urllib.request
    for _ in range(seconds):
        try:
            await asyncio.to_thread(urllib.request.urlopen, BLANK, timeout=1)
            return True
        except Exception:
            await asyncio.sleep(1)
    log("dashboard not answering; loading the held page anyway")
    return False


async def hold_chat(app, tab, chat, name, why=""):
    """Show the held-page marker in a GPU-heavy chat's panes until its agent runs `show`."""
    if await var(chat, "user.deskheld") and not why:
        return
    await chat.async_set_variable("user.deskheld", "1")
    await wait_for_dashboard()
    for i, (pane, url) in enumerate(zip(await browser_panes(tab), saved_urls(name) + [None] * 9), 1):
        await navigate(pane, held_page(url, why), name)
        log_nav(name, i, held_page(url, why), "gpu-taint-hold" if why else "boot-hold")
    runner = await runner_of(await iterm2.async_get_app(chat.connection), name)
    if runner:
        RUNNER_WAIT.pop(name, None)
        await navigate(runner, held_page("", why or "held after a restart"), name)
        log_nav(name, "runner", held_page("", why), "gpu-taint-hold" if why else "boot-hold")
    log(f"{name}: pages held" + (f" ({why})" if why else " after restart"))


_js_ok = {"at": 0, "hosts": set()}


def js_allowed_hosts():
    """Hosts whose pages iTerm2 lets scripts read without asking (Ash answered
    "always allow"). Miso runs JavaScript only in those pages: anywhere else
    iTerm2 would put up a permission dialog, which blocks unattended recovery."""
    if time.time() - _js_ok["at"] > 60:
        import plistlib
        try:
            out = subprocess.run(["defaults", "export", "com.googlecode.iterm2", "-"],
                                 capture_output=True, timeout=10).stdout
            prefs = plistlib.loads(out)
            hosts = set()
            def walk(o):
                if isinstance(o, dict):
                    for k, v in o.items():
                        m = re.match(r"NoSyncBrowserJavaScriptAllowed_(https?://([^:/]+)(:\d+)?)$", str(k))
                        if m and (v == 1 or (isinstance(v, dict) and v.get("episode") == "permanent")):
                            hosts.add(m.group(2))
                            hosts.add(m.group(1))  # the exact origin too
                        walk(v)
            walk(prefs)
            _js_ok.update(at=time.time(), hosts=hosts)
        except Exception as e:
            log(f"js_allowed_hosts: {e}")
    return _js_ok["hosts"]


async def js_ok(pane):
    host = await var(pane, "hostname")
    return bool(host) and host in js_allowed_hosts()


def held_page(url, why=""):
    """The marker page shown instead of a held page; the real address stays saved."""
    from urllib.parse import quote
    return f"{BLANK}?held={quote(url or '', safe='')}" + (f"&why={quote(why, safe='')}" if why else "")


# ---------- tainted GPU ----------
# After a GPU "progress timeout" reset the Mac may survive, but a fresh WebGPU
# page minutes later froze WindowServer (2026-12-06 04:38 -> 04:41). So once a
# reset has happened this boot, miso holds every GPU-heavy page and refuses to
# load one until the next boot, or `miso gpu clear`.

TAINT = HERE / "gpu-tainted"         # {"since": ..., "report": ...} while tainted
GPU_CLEARED = HERE / ".gpu-cleared"  # epoch of the last `miso gpu clear`
REPORT_DIRS = [Path("/Library/Logs/DiagnosticReports"), Path("/Library/Logs/DiagnosticReports/Retired")]


def gpu_resets_since_boot():
    """(time, path) of GPU progress-timeout resets since boot (and since the last clear)."""
    since = boot_time()
    try:
        since = max(since, float(GPU_CLEARED.read_text()))
    except Exception:
        pass
    found = []
    for d in REPORT_DIRS:
        for f in d.glob("gpuEvent-*.ips"):
            try:
                t = f.stat().st_mtime
                if t >= since and "progress timeout" in f.read_text(errors="replace")[:20000]:
                    found.append((t, str(f)))
            except Exception:
                continue
    return sorted(found)


RECOVERIES = HERE / ".gpu-recoveries"  # {"boot", "count", "at" (when it last went up), "cleared" (count at the last clear)}


def gpu_recoveries():
    """The GPU driver's own count of GPU recoveries (hang resets) this boot, from
    IOAccelerator PerformanceStatistics. It goes up on a recovery that leaves no
    gpuEvent report: on 2026-12-06 there were 4 such recoveries (each a WebKit
    3 s watchdog trip) before a fifth one ended in a kernel panic (GFX DATA ABORT)."""
    try:
        out = subprocess.run(["/usr/sbin/ioreg", "-r", "-d", "1", "-c", "IOAccelerator", "-w0"],
                             capture_output=True, text=True, timeout=10).stdout
        return sum(int(n) for n in re.findall(r'"recoveryCount"=(\d+)', out))
    except Exception:
        return 0


def recovery_state():
    """Track the recovery count: (recoveries since boot or the last clear, state)."""
    boot = boot_time()
    try:
        st = json.loads(RECOVERIES.read_text())
    except Exception:
        st = {}
    if st.get("boot") != boot:
        st = {"boot": boot, "count": 0, "at": 0, "cleared": 0}
    n = gpu_recoveries()
    if n > st["count"]:
        st.update(count=n, at=time.time())
        RECOVERIES.write_text(json.dumps(st))
    elif not RECOVERIES.exists():
        RECOVERIES.write_text(json.dumps(st))
    return st["count"] - st["cleared"], st


def gpu_taint():
    """The current taint ({"since", "report"}) or None; refreshes the TAINT file.
    Tainted by a GPU progress-timeout reset report or a driver GPU recovery since
    boot (or since the last `miso gpu clear`)."""
    resets = gpu_resets_since_boot()
    recovered, st = recovery_state()
    if not resets and recovered <= 0:
        TAINT.unlink(missing_ok=True)
        return None
    if resets:
        t, path = resets[0]
        info = {"since": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t)), "report": path, "count": len(resets)}
    else:
        info = {"since": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st["at"])),
                "report": "GPU driver recovery (IOAccelerator recoveryCount)", "count": 0}
    info["recoveries"] = recovered
    TAINT.write_text(json.dumps(info))
    return info

def gpu_json():
    """`miso gpu --json`: the taint in a fixed shape for other programs (the
    native app's misod reads it): tainted, reasons (one line per cause),
    recoveries (driver GPU recoveries since boot or the last clear), resets
    (progress-timeout reset reports, likewise), since (when it started, or null)."""
    taint = gpu_taint()
    resets = gpu_resets_since_boot()
    recovered, _st = recovery_state()
    reasons = [f"GPU progress-timeout reset at {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(t))} ({path})"
               for t, path in resets]
    if recovered > 0:
        reasons.append(f"{recovered} GPU driver recover{'y' if recovered == 1 else 'ies'} (IOAccelerator recoveryCount)")
    return {"tainted": bool(taint), "reasons": reasons, "recoveries": max(recovered, 0),
            "resets": len(resets), "since": taint["since"] if taint else None}


LISTEN_PROMPT = (" Background commands didn't survive the restart either: start again any listeners you rely on "
                 "(huddle wait loops, monitors), catching up from where you left off (the huddle manual's \"Coming back\").")
BOOT_PROMPT = ("[miso, automatic] The Mac just restarted{why}, and miso reopened this chat. "
               "If this project had servers or other background processes running before (dev servers, "
               "watchers, test runners left going), start them again now, the same way as before. "
               "Don't start anything that wasn't running. Then say in one line what you restarted, or that nothing needed it.{held}" + LISTEN_PROMPT)
HOOK_PROMPT = ("[miso, automatic] The Mac just restarted{why}, and miso reopened this chat. "
               "This project's boot hook (.mgr/onboot) has already run to bring its servers back; its output is in "
               ".mgr/onboot.log. Check that everything it should have started is up and working, fix anything that isn't, "
               "then say in one line what state things are in.{held}" + LISTEN_PROMPT)
MGR_PROMPT = (" Also: mgr's diagnosis of why the Mac restarted is in ~/projects/mgr/restart/report.md. "
              "Read it, look closer at anything that needs it (the reports it names), and tell Ash briefly what happened "
              "and what, if anything, should change.")


def chat_command(args):
    if args.cmd_override:  # testing: run something other than claude, locally
        inner = f"cd {shlex.quote(str(args.local_dir or Path.home()))} && {args.cmd_override}"
    elif args.local_dir:
        inner = f"cd {shlex.quote(str(args.local_dir))} && exec {shlex.quote(str(HERE / 'claude-start'))}"
    else:  # mini: deskattach finds ~/projects/<name> or ~/<name> there
        return " ".join(shlex.quote(c) for c in [str(MINI), "--chat", args.name])
    return " ".join(shlex.quote(c) for c in ["/bin/zsh", "-lc", inner])


async def find_chat(app, name=None):
    """(window, tab, session) of the miso chat called name, or any miso chat if name is None."""
    for w in app.terminal_windows:
        for t in w.tabs:
            for s in t.sessions:
                chat = await var(s, "user.deskchat")
                if chat and (name is None or chat == name):
                    return w, t, s
    return None


async def cmd_open(connection, args):
    app = await iterm2.async_get_app(connection)
    urls = [normalize(u) for u in args.urls]
    for i, url in enumerate(urls, 1):
        remember(args.name, i, url)

    found = await find_chat(app, args.name)
    if found:  # already open: switch to it, load any URLs given
        _w, tab, chat = found
        await chat.async_activate(select_tab=True, order_window_front=True)
        if await browser_of(chat) == "chrome":
            wid = await chrome_front(args.name)
            for i, url in enumerate(urls, 1):
                await asyncio.to_thread(chrome.show, wid, i, url)
            return
        panes = await browser_panes(tab)
        for i, url in enumerate(urls):
            if i < len(panes):
                await panes[i].async_load_url(url)
            else:
                await add_browser(chat, tab, url)
        return

    other = await find_chat(app)
    if other is None:
        window = await iterm2.Window.async_create(connection, command=chat_command(args))
        await window.async_set_title(WINDOW_TITLE)
        x, y, w, h = load_session().get("frame") or (await asyncio.to_thread(chrome.workspace))[:4]
        await window.async_set_frame(iterm2.Frame(iterm2.Point(x, y), iterm2.Size(int(w), int(h))))
        await asyncio.sleep(0.5)
        await app.async_refresh()
        tab = window.current_tab
    else:
        tab = await other[0].async_create_tab(command=chat_command(args))
    chat = tab.current_session
    total_cols = chat.grid_size.width
    where = "local" if args.local_dir else "mini"
    await tab.async_set_title(args.name)
    await chat.async_set_name(args.name)
    await chat.async_set_variable("user.deskchat", args.name)
    await chat.async_set_variable("user.deskwhere", where)
    kind = "chrome" if args.chrome else "webkit"
    await chat.async_set_variable("user.deskbrowser", kind)

    if kind == "chrome":
        window = app.get_window_for_tab(tab.tab_id)
        await dock(window)
        await chrome_front(args.name, urls)
        await chat.async_activate(select_tab=True, order_window_front=True)
        return
    hold = BOOT_HOLD and not urls and gpu_heavy(args.name)
    if hold:  # after a restart: a page that hung the GPU mustn't reload itself
        await chat.async_set_variable("user.deskheld", "1")
        log(f"{args.name}: pages held after restart")
    for url in urls or saved_urls(args.name) or [None]:
        shown = held_page(url) if hold and url else url
        await add_browser(chat, tab, shown)
        if shown:
            log_nav(args.name, len(await browser_panes(tab)), shown, "boot-hold" if hold else "restore")
    if other:  # match the chats already in the miso window
        await set_divider(chat, tab, other[2].grid_size.width)
    else:
        await size_chat(chat, tab, total_cols)
    await chat.async_activate(select_tab=True, order_window_front=True)


def chat_args(name):
    """The arguments `miso <name>` would get, for opening a chat by name."""
    local = Path.home() / "projects" / name
    return argparse.Namespace(name=name, urls=[], chrome=False, cmd_override=None,
                              local_dir=local if local.is_dir() else None)


async def cmd_restore(connection):
    """`miso` with no project: reopen the saved miso — every chat, in order,
    with its pages — and select the tab that was selected."""
    session = load_session()
    if not session["chats"]:
        sys.exit("nothing saved yet: open chats with `miso <project>`")
    session = skip_moved(session)
    if not session["chats"]:
        print("miso: every saved chat is in the native miso app; nothing to restore in iTerm2")
        return
    RESTORING.touch()
    try:
        await restore(connection, session)
    finally:
        FULL.unlink(missing_ok=True)


def skip_moved(session):
    """The session without the chats that have moved to the native app (boot
    opt-in on and the project in the app's state): the app restores those, and
    a project must not run in both. Only this restore's copy changes."""
    moved = [n for n in session["chats"] if newapp.moved(n)]
    if moved:
        log(f"restore: skipping {', '.join(moved)} (in the native miso app)")
        session = {**session, "chats": [n for n in session["chats"] if n not in moved],
                   "widths": {k: v for k, v in session.get("widths", {}).items() if k not in moved}}
        if session.get("selected") in moved:
            session["selected"] = session["chats"][0] if session["chats"] else None
    return session


async def restore(connection, session):
    if BOOT_HOLD and hold_due():  # tabs iTerm2 restored itself: hold their GPU-heavy pages before cycling tabs
        mark_held()
        app = await iterm2.async_get_app(connection)
        for name in session["chats"]:
            found = await find_chat(app, name)
            if found and gpu_heavy(name):
                await hold_chat(app, found[1], found[2], name)
    for name in session["chats"]:
        await cmd_open(connection, chat_args(name))
    app = await iterm2.async_get_app(connection)
    # iTerm2 resizes the window as tabs are added, so set the saved frame
    # again now that they all exist, and let it settle before the dividers.
    found = await find_chat(app)
    if found and session.get("frame"):
        x, y, w, h = session["frame"]
        await found[0].async_set_frame(iterm2.Frame(iterm2.Point(x, y), iterm2.Size(w, h)))
        await found[0].async_set_title(WINDOW_TITLE)
        await asyncio.sleep(1)
        await app.async_refresh()
    # Put each divider back. iTerm2 only lays out the visible tab reliably, so
    # show each tab while sizing it.
    for name, cols in session.get("widths", {}).items():
        found = await find_chat(app, name)
        if not found:
            continue
        _w, tab, chat = found
        await chat.async_activate(select_tab=True, order_window_front=False)
        await asyncio.sleep(0.4)
        await app.async_refresh()
        chat = app.get_session_by_id(chat.session_id)
        tab = app.get_tab_by_id(tab.tab_id)
        await set_divider(chat, tab, int(cols))
    found = await find_chat(app)
    if found and session.get("frame"):  # undo any small drift from the layout passes
        x, y, w, h = session["frame"]
        await found[0].async_set_frame(iterm2.Frame(iterm2.Point(x, y), iterm2.Size(w, h)))
    selected = session.get("selected")
    found = await find_chat(app, selected) if selected else None
    if found:
        # Tab switches from the passes above can land after this one, so
        # settle first and check that the right tab ended up selected.
        for _ in range(3):
            await asyncio.sleep(0.5)
            await found[2].async_activate(select_tab=True, order_window_front=True)
            await asyncio.sleep(0.5)
            await app.async_refresh()
            if (await desk_layout(app))[1] == selected:
                break
        if session.get("fullscreen") and not await found[0].async_get_fullscreen():
            await found[0].async_set_fullscreen(True)


async def cmd_gather(connection):
    """Pull miso tabs that were dragged out into their own windows back into the
    main miso window (the one with most chats), in saved order."""
    app = await iterm2.async_get_app(connection)
    wins = []
    for w in app.terminal_windows:
        chats = [t for t in w.tabs if await desk_chat_session(t)]
        if chats:
            wins.append((w, chats))
    if not wins:
        sys.exit("miso gather: no miso window open (run `miso` to restore it)")
    main, _ = max(wins, key=lambda x: len(x[1]))
    strays = [t for w, chats in wins if w is not main for t in chats]
    if not strays:
        print("miso gather: every chat is already in the miso window")
        return
    order = (load_session() or {}).get("chats", [])
    names = {}
    for t in list(main.tabs) + strays:
        names[t.tab_id] = await var(await desk_chat_session(t), "user.deskchat") if await desk_chat_session(t) else ""
    rank = lambda t: order.index(names[t.tab_id]) if names[t.tab_id] in order else len(order)
    tabs = sorted(list(main.tabs) + strays, key=rank)
    await main.async_set_tabs(tabs)
    await strays[0].async_select()
    await main.async_activate()
    print("miso gather: brought back " + ", ".join(names[t.tab_id] for t in strays))


async def cmd_status(connection, name):
    """`miso status [chat]`: what each of a chat's browser panes holds right now,
    as JSON. Asks each page for its address; a page that doesn't answer within
    5 s is reported as not responding (crashed, or hung on a frame)."""
    app = await iterm2.async_get_app(connection)
    found = await find_chat(app, name)
    if not found:
        sys.exit(f"miso status: no chat {name!r} open")
    _w, tab, chat = found
    name = await var(chat, "user.deskchat")
    last = {}
    if NAVLOG.exists():
        for line in NAVLOG.read_text().splitlines()[-500:]:
            try:
                e = json.loads(line)
            except Exception:
                continue
            if e.get("chat") == name:
                last[e["pane"]] = e
    out = {"chat": name, "showing": (app.get_window_for_tab(tab.tab_id).current_tab.tab_id == tab.tab_id),
           "paused": bool(await var(chat, "user.deskpaused")), "held": bool(await var(chat, "user.deskheld")), "waiting": bool(await var(chat, "user.deskwaiting")),
           "panes": []}
    for i, pane in enumerate(await browser_panes(tab), 1):
        out["panes"].append(await pane_info(pane, i, last))
    runner = await runner_of(app, name)
    out["runner"] = await pane_info(runner, "runner", last) if runner else None
    print(json.dumps(out, indent=2))


async def cmd_close_pane(connection, name, number):
    """`miso close <chat> <n>`: close browser pane n (2 or more) for good, and forget its page."""
    app = await iterm2.async_get_app(connection)
    found = await find_chat(app, name)
    if not found:
        sys.exit(f"miso close: no chat {name!r} open")
    _w, tab, _chat = found
    panes = await browser_panes(tab)
    if not 2 <= number <= len(panes):
        sys.exit(f"miso close: {name} has panes 1–{len(panes)}; pane 1 stays (use `show blank` to empty it)")
    await panes[number - 1].async_close(force=True)
    state = load_state()
    old = state.get(name, {})
    state[name] = {str(i if i < number else i - 1): u for k, u in old.items()
                   for i in [int(k)] if i != number}
    STATE.write_text(json.dumps(state, indent=2, ensure_ascii=False))
    for i, pane in enumerate(await browser_panes(tab), 1):  # renumber the panes after it
        await pane.async_set_variable("user.deskpane", str(i))
    log(f"{name}: closed pane {number}")
    print(f"miso close: closed {name} pane {number}")


async def cmd_full(connection, name, on):
    """`miso full <chat>`: pane 1 fills the screen (window fullscreen, pane maximized);
    `miso unfull <chat>` puts it back."""
    app = await iterm2.async_get_app(connection)
    found = await find_chat(app, name)
    if not found:
        sys.exit(f"miso full: no chat {name!r} open")
    window, tab, chat = found
    panes = await browser_panes(tab)
    if not panes:
        sys.exit(f"miso full: {name} has no browser pane")
    state = await var(chat, "user.deskfull")  # JSON {cols, fullscreen, frame} while full
    if on == bool(state):
        print(f"miso: {name} is already {'full' if on else 'normal'}")
        return
    await chat.async_activate(select_tab=True, order_window_front=True)
    if on:
        # Shrink the chat column rather than maximizing the pane: a maximized pane
        # hides the chat from iTerm2's API, so it couldn't be found to undo it.
        was = await window.async_get_fullscreen()
        f = await window.async_get_frame()
        await chat.async_set_variable("user.deskfull", json.dumps(
            {"cols": chat.grid_size.width, "fullscreen": was,
             "frame": [f.origin.x, f.origin.y, f.size.width, f.size.height]}))
        FULL.touch()  # keep the watcher from saving the fullscreen geometry as the miso's
        if not was:
            await window.async_set_fullscreen(True)
            await asyncio.sleep(1.5)
        await set_divider(chat, tab, 2)
    else:
        try:
            saved = json.loads(state)
        except ValueError:  # the first version stored "<cols>,<was fullscreen 0|1>"
            cols, was = state.split(",")
            frame = load_session().get("frame")
            saved = {"cols": int(cols), "fullscreen": was == "1", "frame": frame}
        if not saved.get("frame") or saved["frame"][2] < 600:
            saved["frame"] = [3, 109, 1733, 979]
        if not saved["fullscreen"]:
            await window.async_set_fullscreen(False)
            await asyncio.sleep(1.5)
            x, y, w, h = saved["frame"]
            await window.async_set_frame(iterm2.util.Frame(iterm2.util.Point(x, y), iterm2.util.Size(w, h)))
            await asyncio.sleep(0.5)
        await set_divider(chat, tab, saved["cols"])
        await chat.async_set_variable("user.deskfull", "")
        RESTORING.unlink(missing_ok=True)
    log(f"{name}: {'full' if on else 'unfull'}")
    print(f"miso: {name} pane 1 {'fills the screen' if on else 'back to normal'}")


async def cmd_adopt(connection, name, urls):
    """Turn the tab this command runs in into the miso chat <name>: add browser
    panes, size the chat, and move the tab into the miso window."""
    session_id = os.environ.get("ITERM_SESSION_ID", "").split(":")[-1]
    app = await iterm2.async_get_app(connection)
    chat = app.get_session_by_id(session_id)
    if chat is None:
        sys.exit("miso adopt: run this inside an iTerm2 session")
    window, tab = app.get_window_and_tab_for_session(chat)
    found = await find_chat(app, name)
    if found and found[2] is not chat:
        sys.exit(f"miso adopt: a chat called {name} is already open")
    other = await find_chat(app)
    if other and other[0] is not window:  # join the miso window first
        dest = other[0]
        await dest.async_set_tabs(list(dest.tabs) + [tab])
        await asyncio.sleep(0.5)
        await app.async_refresh()
        chat = app.get_session_by_id(session_id)
        _w, tab = app.get_window_and_tab_for_session(chat)
    total_cols = chat.grid_size.width
    await tab.async_set_title(name)
    await chat.async_set_variable("user.deskchat", name)
    await chat.async_set_variable("user.deskwhere", "local")
    await chat.async_set_variable("user.deskbrowser", "webkit")
    urls = [normalize(u) for u in urls] or saved_urls(name)
    for i, url in enumerate(urls, 1):
        remember(name, i, url)
        await add_browser(chat, tab, url)
    if other and other[2] is not chat:
        # A moved tab still reports its old window's size, so copy the width
        # of a chat already in the miso window instead.
        await set_divider(chat, tab, other[2].grid_size.width)
    else:
        await size_chat(chat, tab, total_cols)
    await chat.async_activate(select_tab=True, order_window_front=True)


async def cmd_migrate(connection, target):
    """Switch every open miso chat to target: 'webkit' (iTerm2 browser panes
    in the tab) or 'chrome' (a docked Chrome window per chat)."""
    app = await iterm2.async_get_app(connection)
    # Clicked links: iTerm2's own browser for webkit, the default browser for chrome.
    await iterm2.async_set_preference(connection, "NoSyncOpenLinksInApp", target == "webkit")
    desk_window, current = None, None
    for w in app.terminal_windows:
        for t in w.tabs:
            chat = await desk_chat_session(t)
            if not chat:
                continue
            desk_window = w
            name = await chat.async_get_variable("user.deskchat")
            if t is w.current_tab:
                current = name
            if await browser_of(chat) == target:
                continue
            await chat.async_set_variable("user.deskbrowser", target)
            if target == "chrome":
                for pane in await browser_panes(t):
                    await pane.async_close(force=True)
                await asyncio.to_thread(chrome.ensure_window, name, saved_urls(name))
            else:
                await asyncio.to_thread(chrome.close_window, name)
            print(f"{name}: now {target}")
    if desk_window is None:
        sys.exit("no miso chats open")
    if target == "chrome":
        await dock(desk_window)
        if current:
            await chrome_front(current)
        return
    # webkit: give the miso window the whole screen back, then add the panes.
    x, y, w, h, _ = await asyncio.to_thread(chrome.workspace)
    await desk_window.async_set_frame(iterm2.Frame(iterm2.Point(x, y), iterm2.Size(int(w), int(h))))
    await asyncio.sleep(0.5)
    await app.async_refresh()
    for t in desk_window.tabs:
        chat = await desk_chat_session(t)
        if chat and not await browser_panes(t):
            name = await chat.async_get_variable("user.deskchat")
            total = chat.grid_size.width
            for url in saved_urls(name) or [None]:
                await add_browser(chat, t, url)
            await size_chat(chat, t, total)


def normalize(url):
    return url if "://" in url else "https://" + url


# ---------- miso watch ----------

async def handle_show(app, session_id, value):
    try:
        # iTerm2 base64-decodes SetUserVar values itself.
        pane, _nonce, url = value.split("|", 2)
        pane = "runner" if pane == "runner" else max(1, int(pane))
    except Exception as e:
        log(f"bad deskshow value from {session_id}: {e}")
        return
    session = app.get_session_by_id(session_id)
    if session is None:
        return
    _window, tab = app.get_window_and_tab_for_session(session)
    name = await session.async_get_variable("user.deskchat")
    if pane == "runner":
        if name:
            await runner_show(app, tab, session, name, url)
        return
    if name and await browser_of(session) == "chrome":
        log(f"{name}: chrome tab {pane} <- {url}")
        remember(name, pane, url)
        wid = await asyncio.to_thread(chrome.ensure_window, name, saved_urls(name))
        await asyncio.to_thread(chrome.show, wid, pane, url)
        return
    panes = await browser_panes(tab)
    added = False
    while len(panes) < pane:
        await add_browser(session, tab, None)
        panes = await browser_panes(tab)
        added = True
    if added:
        await size_chat(session, tab, sum(s.grid_size.width for s in tab.sessions))
    if url in ("about:blank", "https://about:blank", "http://about:blank", "blank", "https://blank"):
        url = BLANK + "?blank=1"  # iTerm2 refuses about:blank; this page runs nothing
    taint = gpu_taint() if gpu_heavy(name) and not url.startswith(BLANK) else None
    if taint:
        why = f"GPU reset at {taint['since']}: no GPU-heavy pages until a reboot (or miso gpu clear)"
        log(f"{name}: pane {pane} <- {url} REFUSED ({why})")
        log_nav(name, pane, url, "show-refused-gpu-tainted")
        remember(name, pane, url)
        await hold_chat(app, tab, session, name, why)
        return
    viewing = (await gpu_in_view(app, tab)) if gpu_heavy(name) and not url.startswith(BLANK) else None
    if viewing:
        # another GPU-heavy chat is in front of Ash: it keeps the GPU until Ash leaves it
        remember(name, pane, url)
        log(f"{name}: pane {pane} <- {url} waiting ({viewing} is in view)")
        log_nav(name, pane, url, "show-waiting")
        live = await live_gpu(session, name)
        for p in await browser_panes(tab):
            if live or await var(p, "user.deskpane") == str(pane):
                await blank_pane(p, name, gpu_page(viewing, url))
        await session.async_set_variable("user.deskpaused", "1")
        await session.async_set_variable("user.deskwaiting", "1")
        if await var(session, "user.deskheld"):
            await session.async_set_variable("user.deskheld", "")
        return
    if gpu_heavy(name) and not url.startswith(BLANK):
        await one_gpu_page(app, keep=tab)
        RUNNER_WAIT.pop(name, None)
        runner = await runner_of(app, name)
        if runner and await var(runner, "name") != "paused":
            log(f"{name}: runner blanked (a page loads in the tab instead)")
            log_nav(name, "runner", BLANK, "runner-yields-to-tab")
            await blank_pane(runner, name, gpu_page(f"{name}'s tab"))
        if await var(session, "user.deskpaused") or await var(session, "user.deskwaiting"):
            # its other panes were paused: bring them back along with this one
            await session.async_set_variable("user.deskpaused", "")
            await session.async_set_variable("user.deskwaiting", "")
            for p, u in zip(panes, saved_urls(name)):
                if await var(p, "user.deskpane") != str(pane) and real_url(u):
                    asyncio.create_task(navigate(p, u, name))
    log(f"{session_id}: pane {pane} <- {url}")
    log_nav(name, pane, url, "show")
    if await var(session, "user.deskheld"):
        await session.async_set_variable("user.deskheld", "")
        log(f"{name}: released (show)")
    remember(await session.async_get_variable("user.deskchat"), pane, url)
    await navigate(panes[pane - 1], url, name)


async def navigate(pane, url, name):
    """Load url in a pane and check it took: iTerm2 sometimes ignores a load
    (seen with the dashboard and the visualiser), so read the address back and,
    if it didn't change, navigate from inside the page."""
    try:
        await pane.async_load_url(url)
    except Exception as e:
        log(f"{name}: load_url failed: {e}")
    await asyncio.sleep(2)
    origin = re.match(r"https?://[^/?#]+", url)
    if not origin or origin.group(0) not in js_allowed_hosts():
        return  # can't check without a permission dialog
    try:
        now = await pane.async_eval_javascript("return location.href", timeout=5)
    except Exception as e:
        log(f"{name}: page didn't answer after load ({str(e)[:80]})")
        return
    if isinstance(now, str) and now.rstrip("/") == url.rstrip("/"):
        return
    log(f"{name}: load ignored (still {now}); navigating from inside the page")
    try:
        await pane.async_eval_javascript(
            f"window.onbeforeunload = null; setTimeout(() => location.replace({json.dumps(url)}), 0); return true",
            timeout=10)
    except Exception as e:
        log(f"{name}: in-page navigation failed: {e}")


async def desk_chat_session(tab):
    for s in tab.sessions:
        if await var(s, "user.deskchat"):
            return s
    return None


_capturing = set()


async def capture_url(app, pane):
    """Save the page a miso browser pane is showing. iTerm2 only exposes the
    hostname, so read location.href with JavaScript; iTerm2 asks once per site
    before allowing that."""
    if pane.session_id in _capturing:
        return
    _capturing.add(pane.session_id)
    try:
        number = await pane.async_get_variable("user.deskpane")
        if not number or not await pane.async_get_variable("hostname"):
            return  # not a miso pane, or not showing a web page
        _w, tab = app.get_window_and_tab_for_session(pane)
        chat = await desk_chat_session(tab) if tab else None
        name = await chat.async_get_variable("user.deskchat") if chat else None
        if not name:
            return
        if not await js_ok(pane):
            return
        url = await pane.async_eval_javascript("return location.href", timeout=120)
        if isinstance(url, str) and url.startswith("http") and not url.startswith(BLANK):
            if saved_urls(name)[int(number) - 1:int(number)] != [url]:
                remember(name, number, url)
                log(f"{name}: pane {number} is now {url}")
    except Exception as e:
        log(f"capture_url: {e}")
    finally:
        _capturing.discard(pane.session_id)


async def watch_pane(connection, app, session_id):
    """Save a miso browser pane's page whenever its title or host changes."""
    await asyncio.sleep(2)  # miso sets user.deskpane just after creating the pane
    pane = app.get_session_by_id(session_id)
    if pane is None or not await pane.async_get_variable("user.deskpane"):
        return

    async def on_change(variable):
        async with iterm2.VariableMonitor(
            connection, iterm2.VariableScopes.SESSION, variable, session_id
        ) as mon:
            while True:
                await mon.async_get()
                await asyncio.sleep(1)  # let the page settle
                p = app.get_session_by_id(session_id)
                if p:
                    asyncio.create_task(capture_url(app, p))

    await asyncio.gather(on_change("name"), on_change("hostname"))


BLANK = "http://localhost:8700/paused"  # served by the mgr dashboard; about:blank is refused by load_url


async def blank_pane(pane, name, page=BLANK):
    """Navigate a pane to the paused page. Some pages ignore a plain load (a
    beforeunload handler, say), so navigate from inside the page first."""
    if not await js_ok(pane):
        try:
            await pane.async_load_url(page)
        except Exception as e:
            log(f"pause {name}: {e}")
        return
    try:
        await pane.async_eval_javascript(
            f"window.onbeforeunload = null; setTimeout(() => location.replace({json.dumps(page)}), 0); return true",
            timeout=20)
        return
    except Exception as e:
        log(f"pause {name}: in-page navigation failed ({e}); trying load_url")
    try:
        await pane.async_load_url(page)
    except Exception as e:
        log(f"pause {name}: {e}")


def gpu_page(by, wait=None):
    """The paused page for a GPU-heavy chat that another (by) has the GPU from."""
    from urllib.parse import quote
    return f"{BLANK}?gpu={quote(by or '', safe='')}" + (f"&wait={quote(wait, safe='')}" if wait else "")


_tab_locks = {}


def tab_lock(name):
    """Pause and resume of one chat take turns, so a quick switch back can't
    blank the tab you're looking at."""
    return _tab_locks.setdefault(name, asyncio.Lock())


def is_showing(app, tab):
    window = app.get_window_for_tab(tab.tab_id)
    return bool(window and window.current_tab and window.current_tab.tab_id == tab.tab_id)


async def chat_of(tab):
    """(chat session, name) of a miso tab, or (None, None)."""
    chat = await desk_chat_session(tab)
    return (chat, await var(chat, "user.deskchat")) if chat else (None, None)


async def live_gpu(chat, name):
    """A GPU-heavy chat whose pages are running (not paused or held)."""
    return bool(chat and gpu_heavy(name) and not await var(chat, "user.deskpaused")
                and not await var(chat, "user.deskheld"))


def desk_tabs(app):
    return [t for w in app.terminal_windows for t in w.tabs]


async def leave_tab(app, tab):
    """Save the pages of the tab being left (they keep running). If it is the
    GPU-heavy chat in view and another one is waiting for the GPU, hand it over."""
    chat, name = await chat_of(tab)
    if not chat or await var(chat, "user.deskheld") or await var(chat, "user.deskpaused"):
        return
    for pane in await browser_panes(tab):
        asyncio.create_task(capture_url(app, pane))
    if not gpu_heavy(name):
        return
    for t in desk_tabs(app):
        c, n = await chat_of(t)
        if c and t.tab_id != tab.tab_id and await var(c, "user.deskwaiting"):
            await asyncio.sleep(RESUME_DEBOUNCE)
            if is_showing(app, tab):
                return  # came straight back
            log(f"{n}: you left {name}; it gets the GPU it was waiting for")
            await take_gpu(app, t)
            return


async def bump(app, tab, by):
    """Pause a GPU-heavy chat's pages because chat `by` is taking the GPU."""
    chat, name = await chat_of(tab)
    if not await live_gpu(chat, name):
        return
    async with tab_lock(name):
        if await var(chat, "user.deskpaused"):
            return
        panes = await browser_panes(tab)
        for pane in panes:
            await capture_url(app, pane)  # save first, then blank
        for pane in panes:
            await blank_pane(pane, name, gpu_page(by))
        runner = await runner_of(app, name)
        if runner:
            await blank_pane(runner, name, gpu_page(by))
            log_nav(name, "runner", gpu_page(by), "bumped")
        await chat.async_set_variable("user.deskpaused", "1")
        log(f"{name}: paused ({by} has the GPU)")


RESUME_DEBOUNCE = 2   # seconds a tab must stay shown before its paused pages reload
TEARDOWN_WAIT = 3     # seconds to let a blanked WebGPU page release the GPU before another loads


async def one_gpu_page(app, keep):
    """At most one GPU-heavy chat's pages alive across the miso: pause every
    other one (and give the GPU time to let go) before keep's load. Two WebGPU
    pages at once hung the GPU on Dec 4 and again at 04:38 on Dec 6."""
    _c, by = await chat_of(keep)
    blanked = False
    for t in desk_tabs(app):
        if t.tab_id == keep.tab_id:
            continue
        chat, name = await chat_of(t)
        if await live_gpu(chat, name):
            await bump(app, t, by)
            blanked = True
    if blanked:
        await asyncio.sleep(TEARDOWN_WAIT)


async def take_gpu(app, tab):
    """Give a GPU-heavy chat the GPU: pause the other one, reload its pages."""
    chat, name = await chat_of(tab)
    if not chat or await var(chat, "user.deskheld"):
        return
    await one_gpu_page(app, keep=tab)
    async with tab_lock(name):
        if not await var(chat, "user.deskpaused"):
            return
        await chat.async_set_variable("user.deskpaused", "")
        await chat.async_set_variable("user.deskwaiting", "")
        pending = RUNNER_WAIT.pop(name, None)
        if pending:
            for pane in await browser_panes(tab):
                await blank_pane(pane, name, gpu_page(f"{name}'s runner window"))
            runner = await ensure_runner(app, name)
            log_nav(name, "runner", pending, "resume")
            asyncio.create_task(navigate(runner, pending, name))
            log(f"{name}: runner resumed (has the GPU)")
            return
        for pane, url in zip(await browser_panes(tab), saved_urls(name)):
            if real_url(url):
                log_nav(name, await var(pane, "user.deskpane"), url, "resume")
                asyncio.create_task(navigate(pane, url, name))
        log(f"{name}: resumed (has the GPU)")


async def enter_tab(app, tab):
    """Switching to a paused GPU-heavy chat gives it the GPU."""
    chat, name = await chat_of(tab)
    if not chat or await var(chat, "user.deskheld"):
        return  # held after a restart until the agent runs `show`
    await asyncio.sleep(RESUME_DEBOUNCE)  # a quick flick through tabs loads nothing
    if not is_showing(app, tab):
        return
    if await var(chat, "user.deskpaused"):
        await take_gpu(app, tab)
    elif await live_gpu(chat, name):
        await one_gpu_page(app, keep=tab)  # in case two got going (a restore, say)


async def gpu_in_view(app, other_than):
    """The name of a live GPU-heavy chat showing in some window, other than this tab."""
    for w in app.terminal_windows:
        t = w.current_tab
        if t and t.tab_id != other_than.tab_id:
            chat, name = await chat_of(t)
            if await live_gpu(chat, name):
                return name
    return None


# ---------- runner windows ----------
# WebKit stops requestAnimationFrame in a browser pane whose tab is hidden
# (measured 2026-12-06: 0 fps, visibilityState "hidden"), but not in a separate
# window that is covered by others (60 fps, "visible", for as long as measured).
# So a chat can run GPU tests in its own window behind the miso window.

RUNNER_WAIT = {}  # chat name -> url a `show --runner` is waiting to load (another GPU-heavy chat in view)


async def runner_of(app, name):
    for w in app.terminal_windows:
        for t in w.tabs:
            for s in t.sessions:
                if await var(s, "user.deskrunner") == name:
                    return s
    return None


def screen_frame():
    """The main screen's visible frame (x, y, w, h), Cocoa coordinates."""
    js = ('ObjC.import("AppKit"); var v = $.NSScreen.mainScreen.visibleFrame; '
          'JSON.stringify([v.origin.x, v.origin.y, v.size.width, v.size.height])')
    try:
        return json.loads(subprocess.run(["osascript", "-l", "JavaScript", "-e", js],
                                         capture_output=True, text=True, timeout=10).stdout)
    except Exception:
        return [0, 90, 1736, 998]


async def ensure_runner(app, name):
    """The chat's runner window's browser session, created behind the miso window if needed."""
    runner = await runner_of(app, name)
    if runner:
        return runner
    front = app.current_terminal_window
    window = await iterm2.Window.async_create(app.connection, profile=BROWSER_PROFILE)
    runner = window.current_tab.current_session
    await runner.async_set_variable("user.deskrunner", name)
    x, y, w, h = await asyncio.to_thread(screen_frame)
    await window.async_set_frame(iterm2.Frame(iterm2.Point(x, y), iterm2.Size(w, h)))
    await window.async_set_title(f"{name} runner")
    if front:
        await front.async_activate()  # back behind the window Ash was using
    log(f"{name}: runner window opened")
    return runner


async def close_runner(app, name):
    runner = await runner_of(app, name)
    if runner:
        RUNNER_WAIT.pop(name, None)
        await runner.async_close(force=True)
        log(f"{name}: runner window closed")
    return bool(runner)


async def runner_show(app, tab, chat, name, url):
    """`show --runner <url>`: load url in the chat's runner window, under the GPU rules."""
    if url in ("about:blank", "https://about:blank", "http://about:blank", "blank", "https://blank"):
        RUNNER_WAIT.pop(name, None)
        runner = await runner_of(app, name)
        log(f"{name}: runner <- blank")
        log_nav(name, "runner", BLANK + "?blank=1", "show-runner")
        if runner:
            await navigate(runner, BLANK + "?blank=1", name)
        return
    if gpu_heavy(name):
        taint = gpu_taint()
        if taint:
            why = f"GPU reset at {taint['since']}: no GPU-heavy pages until a reboot (or miso gpu clear)"
            log(f"{name}: runner <- {url} REFUSED ({why})")
            log_nav(name, "runner", url, "show-refused-gpu-tainted")
            await hold_chat(app, tab, chat, name, why)
            return
        viewing = await gpu_in_view(app, tab)
        if viewing:
            RUNNER_WAIT[name] = url
            log(f"{name}: runner <- {url} waiting ({viewing} is in view)")
            log_nav(name, "runner", url, "show-runner-waiting")
            live = await live_gpu(chat, name)
            runner = await runner_of(app, name)
            for p in ([runner] if runner else []) + ((await browser_panes(tab)) if live else []):
                await blank_pane(p, name, gpu_page(viewing, url))
            await chat.async_set_variable("user.deskpaused", "1")
            await chat.async_set_variable("user.deskwaiting", "1")
            return
        await one_gpu_page(app, keep=tab)
    RUNNER_WAIT.pop(name, None)
    for flag in ("user.deskpaused", "user.deskwaiting", "user.deskheld"):
        if await var(chat, flag):
            await chat.async_set_variable(flag, "")
    if gpu_heavy(name):
        for pane in await browser_panes(tab):  # one GPU page per chat too: the tab's panes step aside
            if await var(pane, "name") != "paused":
                await capture_url(app, pane)
                await blank_pane(pane, name, gpu_page(f"{name}'s runner window"))
    runner = await ensure_runner(app, name)
    log(f"{name}: runner <- {url}")
    log_nav(name, "runner", url, "show-runner")
    await navigate(runner, url, name)


async def pane_info(pane, label, last):
    info = {"pane": label, "title": await var(pane, "name"), "host": await var(pane, "hostname"),
            "last_load": last.get(label)}
    if not await js_ok(pane):
        info.update(responding=None, note="not checked: iTerm2 would ask permission to run scripts on this site")
        return info
    try:
        r = await pane.async_eval_javascript(
            "return JSON.stringify({url: location.href, readyState: document.readyState, "
            "loadedFor: Math.round(performance.now() / 1000), visibility: document.visibilityState})", timeout=5)
        info.update(json.loads(r), responding=True)
    except Exception as e:
        info.update(responding=False, error=str(e)[:120])
    return info


async def cmd_runner(connection, name, off):
    app = await iterm2.async_get_app(connection)
    if off:
        print(f"{name}: runner window " + ("closed" if await close_runner(app, name) else "wasn't open"))
        return
    runner = await runner_of(app, name)
    print(json.dumps({"chat": name, "open": bool(runner),
                      **({"runner": await pane_info(runner, "runner", {})} if runner else {})}, indent=2))


async def adopt_link_tab(app, session_id, last_desk_tab):
    """A link clicked in a miso chat, or in one of its pages, opens a new browser tab. Pull that page into
    the chat's right-hand pane instead, and close the extra tab."""
    # Act as soon as iTerm2 has put the session in a tab: every moment the new
    # tab is showing is visible as a flash.
    for _ in range(50):
        s = app.get_session_by_id(session_id)
        window, tab = app.get_window_and_tab_for_session(s) if s else (None, None)
        if tab is not None:
            break
        await asyncio.sleep(0.01)
    else:
        return
    if len(tab.sessions) != 1:
        return
    if await s.async_get_variable("user.deskpane"):
        return
    profile = await s.async_get_profile()
    if profile.all_properties.get("Custom Command") != "Browser":
        return
    target = app.get_tab_by_id(last_desk_tab.get(window.window_id, ""))
    if target is None or target is tab:
        return
    chat = await desk_chat_session(target)
    if chat is None:
        return

    name = await chat.async_get_variable("user.deskchat")
    url = profile.all_properties.get("Initial URL")
    has_url = bool(url and url != "about:blank")
    if has_url:  # switch back first, so the stray tab disappears from view at once
        await chat.async_activate(select_tab=True, order_window_front=False)
    panes = await browser_panes(target)
    # Replace the pane the click came from if it was a browser pane (a link in
    # a page); otherwise (a link in the chat) the first pane.
    if target.current_session in panes:
        panes.remove(target.current_session)
        panes.insert(0, target.current_session)
    if has_url:
        # Best case: load the link in the existing pane, so Back still works.
        log(f"link tab: loading {url} in {name}'s pane")
        number = await panes[0].async_get_variable("user.deskpane") if panes else "1"
        remember(name, number, url)
        await s.async_close(force=True)
        if panes:
            await panes[0].async_load_url(url)
        else:
            await add_browser(chat, target, url)
    else:
        # No URL available: move the new page into the pane's place.
        log(f"link tab: no URL in profile; moving page into {name}'s pane")
        total = sum(x.grid_size.width for x in target.sessions)
        if panes:
            number = await panes[0].async_get_variable("user.deskpane")
            await app.async_move_session_beside(s, panes[0], iterm2.NavigationDirection.BELOW)
            await panes[0].async_close(force=True)
        else:
            number = "1"
            await app.async_move_session_beside(s, chat, iterm2.NavigationDirection.RIGHT)
        await s.async_set_variable("user.deskpane", number)
        await size_chat(chat, target, total)
    await chat.async_activate(select_tab=True, order_window_front=False)


async def cmd_watch(connection):
    app = await iterm2.async_get_app(connection)
    last_desk_tab = {}  # window_id -> tab_id of the miso chat tab last selected
    previous_tab = {"id": None}  # the tab selected before the current one

    async def per_session(session_id):
        asyncio.create_task(watch_pane(connection, app, session_id))
        async with iterm2.VariableMonitor(
            connection, iterm2.VariableScopes.SESSION, "user.deskshow", session_id
        ) as mon:
            while True:
                value = await mon.async_get()
                if value:
                    asyncio.create_task(handle_show(app, session_id, value))

    async def track_focus():
        async with iterm2.FocusMonitor(connection) as mon:
            while True:
                update = await mon.async_get_next_update()
                if update.selected_tab_changed:
                    save_session(*await desk_layout(app))
                    tab_id = update.selected_tab_changed.tab_id
                    tab = app.get_tab_by_id(tab_id)
                    left = app.get_tab_by_id(previous_tab["id"] or "")
                    if left and left.tab_id != tab_id:
                        asyncio.create_task(leave_tab(app, left))
                    if tab:
                        asyncio.create_task(enter_tab(app, tab))
                    previous_tab["id"] = tab_id
                    chat = await desk_chat_session(tab) if tab else None
                    if chat:
                        window = app.get_window_for_tab(tab_id)
                        if window:
                            last_desk_tab[window.window_id] = tab_id
                        if await browser_of(chat) == "chrome":
                            name = await chat.async_get_variable("user.deskchat")
                            asyncio.create_task(chrome_front(name))

    async def track_layout():
        async with iterm2.LayoutChangeMonitor(connection) as mon:
            while True:
                await mon.async_get()
                save_session(*await desk_layout(app))

    async def track_geometry():
        # Resizing the window or dragging a divider sends no event, so check
        # every few seconds.
        while True:
            await asyncio.sleep(5)
            try:
                names, selected = await desk_layout(app)
                if names:
                    save_session(names, selected, await desk_geometry(app))
            except Exception as e:
                log(f"track_geometry: {e}")

    async def watch_new_sessions():
        async with iterm2.NewSessionMonitor(connection) as mon:
            while True:
                session_id = await mon.async_get()
                asyncio.create_task(adopt_link_tab(app, session_id, last_desk_tab))

    # Seed: the currently selected tab in each window, if it's a miso chat.
    for w in app.terminal_windows:
        if w.current_tab and await desk_chat_session(w.current_tab):
            last_desk_tab[w.window_id] = w.current_tab.tab_id

    holding = hold_due()
    if holding:
        mark_held()
    for w in app.terminal_windows:
        for t in w.tabs:
            chat = await desk_chat_session(t)
            name = await var(chat, "user.deskchat") if chat else None
            if chat and gpu_heavy(name) and holding:
                asyncio.create_task(hold_chat(app, t, chat, name))
            # a runner window iTerm2 restored would reload its GPU page: close it
            # (by its marker, or by its title in case the marker wasn't restored)
            title = (await w.async_get_variable("titleOverride")) or ""
            for s in t.sessions:
                if holding and (await var(s, "user.deskrunner") or (title.endswith(" runner") and not chat)):
                    log(f"closing the runner window iTerm2 restored ({title})")
                    asyncio.create_task(s.async_close(force=True))
        if w.current_tab and await desk_chat_session(w.current_tab):
            previous_tab["id"] = w.current_tab.tab_id

    if not holding:
        # one GPU-heavy chat live: the one in view if any, else the first
        live = [t for t in desk_tabs(app) if await live_gpu(*await chat_of(t))]
        if len(live) > 1:
            keep = next((t for t in live if is_showing(app, t)), live[0])
            asyncio.create_task(one_gpu_page(app, keep))
    log("miso watcher running")
    asyncio.create_task(track_focus())
    asyncio.create_task(watch_new_sessions())
    asyncio.create_task(track_layout())
    asyncio.create_task(track_geometry())

    async def track_gpu():
        """On a GPU reset this boot, hold every GPU-heavy page (see gpu_taint)."""
        tainted = None
        while True:
            taint = await asyncio.to_thread(gpu_taint)
            if taint and not tainted:
                why = f"GPU reset at {taint['since']}: no GPU-heavy pages until a reboot (or miso gpu clear)"
                log(f"GPU TAINTED: {why} ({taint['report']})")
                for w in app.terminal_windows:
                    for t in w.tabs:
                        chat = await desk_chat_session(t)
                        name = await var(chat, "user.deskchat") if chat else None
                        if chat and gpu_heavy(name):
                            await hold_chat(app, t, chat, name, why)
            elif tainted and not taint:
                log("GPU taint cleared")
            tainted = taint
            await asyncio.sleep(3)

    asyncio.create_task(track_gpu())
    save_session(*await desk_layout(app))
    await iterm2.EachSessionOnceMonitor.async_foreach_session_create_task(app, per_session)
    await asyncio.Future()  # run until iTerm2 goes away


def watcher_running():
    try:
        os.kill(int(PIDFILE.read_text()), 0)
        return True
    except Exception:
        return False


def start_watcher():
    if watcher_running():
        return
    if LAUNCH_PLIST.exists():  # launchd owns the watcher: ask it to start
        subprocess.run(["launchctl", "kickstart", f"gui/{os.getuid()}/{LAUNCH_LABEL}"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return
    with open(LOGFILE, "a") as logf:
        subprocess.Popen(
            [sys.executable, __file__, "watch"],
            stdout=logf, stderr=logf, stdin=subprocess.DEVNULL, start_new_session=True,
        )


def run_watcher():
    # One watcher at a time, or every link and show would be handled twice. A
    # second copy waits for the lock instead of exiting, so launchd doesn't
    # keep restarting it.
    lock = open(LOCKFILE, "w")
    fcntl.flock(lock, fcntl.LOCK_EX)
    PIDFILE.write_text(str(os.getpid()))
    # retry: wait for iTerm2 to be running (e.g. at login). If iTerm2 quits,
    # this exits and launchd starts a fresh copy, which waits again.
    iterm2.run_forever(cmd_watch, retry=True)


def main():
    argv = sys.argv[1:]
    if argv[:1] == ["watch"]:
        run_watcher()
        return
    if argv == ["gather"]:
        iterm2.run_until_complete(cmd_gather)
        return
    if argv[:1] == ["status"] and len(argv) <= 2:
        name = argv[1] if len(argv) > 1 else os.environ.get("MISO_PROJECT")
        if name and newapp.has(name) and (newapp.boot_enabled() or newapp.health()):
            print(json.dumps(newapp.status(name), indent=2))
            return
        iterm2.run_until_complete(lambda c: cmd_status(c, argv[1] if len(argv) > 1 else None))
        return
    if argv[:1] == ["close"]:
        if len(argv) != 3 or not argv[2].isdigit():
            sys.exit("usage: miso close <chat> <pane-number>")
        iterm2.run_until_complete(lambda c: cmd_close_pane(c, argv[1], int(argv[2])))
        return
    if argv[:1] in (["full"], ["unfull"]):
        if len(argv) != 2:
            sys.exit(f"usage: miso {argv[0]} <chat>")
        iterm2.run_until_complete(lambda c: cmd_full(c, argv[1], argv[0] == "full"))
        return
    if argv[:1] == ["gpu"]:
        if argv[1:] == ["clear"]:
            recent = [t for t, _ in gpu_resets_since_boot() if time.time() - t < 120]
            if recent:
                # Brake: clearing during a reset loop (05:28–05:29 on Dec 6: a reset every 5 s)
                # invites the WindowServer freeze that needs a forced restart.
                sys.exit(f"miso gpu clear: refused, the GPU reset {time.time() - recent[-1]:.0f} s ago "
                         f"({len(recent)} resets in the last 2 min). Wait until it has been quiet for 2 minutes.")
            _n, st = recovery_state()
            if st["at"] and time.time() - st["at"] < 120:
                sys.exit(f"miso gpu clear: refused, the GPU driver recovered from a hang {time.time() - st['at']:.0f} s ago. "
                         "Wait until it has been quiet for 2 minutes.")
            GPU_CLEARED.write_text(str(time.time()))
            st["cleared"] = st["count"]
            RECOVERIES.write_text(json.dumps(st))
            TAINT.unlink(missing_ok=True)
            print("miso gpu: cleared; GPU-heavy pages may load again (agents reload them with show)")
            return
        if argv[1:] == ["--json"]:
            print(json.dumps(gpu_json()))
            return
        taint = gpu_taint()
        print(json.dumps({"tainted": bool(taint), **(taint or {})}, indent=2))
        return
    if argv[:1] == ["runner"]:
        if len(argv) not in (2, 3) or argv[2:] not in ([], ["off"]):
            sys.exit("usage: miso runner <chat> [off]")
        iterm2.run_until_complete(lambda c: cmd_runner(c, argv[1], argv[2:] == ["off"]))
        return
    if argv[:1] in (["heavy"], ["pause"]):
        if len(argv) != 3 or argv[2] not in ("on", "off"):
            sys.exit("usage: miso heavy <chat> on|off   (on, the default: at most one GPU-heavy chat's pages run at a time;\n"
                     "off: the chat's pages do no heavy GPU work and always run)\n"
                     f"not GPU-heavy: {', '.join(sorted(keep_live())) or 'none'}; every other chat is")
        set_pause(argv[1], argv[2] == "on")
        print(f"{argv[1]}: GPU-heavy {argv[2]}; restart the watcher to apply: "
              "launchctl kickstart -k gui/$(id -u)/org.mgr.miso-watch")
        return
    if argv == ["--write-prompts"]:
        write_prompts()
        return
    if argv == ["--boot"]:
        # at login (restart/onboot.sh): restore the miso with GPU-heavy pages held;
        # the chats' boot prompts were written earlier by --write-prompts
        if not prompts_written():
            write_prompts()
        global BOOT_HOLD
        BOOT_HOLD = True
        start_watcher()
        iterm2.run_until_complete(cmd_restore)
        return
    if argv[:1] == ["migrate"]:
        target = argv[1] if len(argv) > 1 else ""
        if target not in ("webkit", "chrome"):
            sys.exit("usage: miso migrate webkit|chrome")
        iterm2.run_until_complete(lambda c: cmd_migrate(c, target))
        return
    if argv[:1] == ["adopt"]:
        if len(argv) < 2:
            sys.exit("usage: miso adopt <name> [url ...]   (turns this tab into a miso chat)")
        iterm2.run_until_complete(lambda c: cmd_adopt(c, argv[1], argv[2:]))
        return
    ap = argparse.ArgumentParser(prog="miso", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("name", nargs="?", help="project: ~/projects/<name> here, else on the mini (omit to restore the saved miso)")
    ap.add_argument("urls", nargs="*", help="pages for the right-hand pane(s)")
    ap.add_argument("--chrome", action="store_true",
                    help="use a docked Chrome window instead of iTerm2's built-in (WebKit) panes")
    ap.add_argument("--cmd", dest="cmd_override", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args.name is None:
        start_watcher()
        iterm2.run_until_complete(cmd_restore)
        return
    if not args.name or "/" in args.name or args.name.startswith("-"):
        ap.error(f"bad project name {args.name!r}")
    local = Path.home() / "projects" / args.name
    args.local_dir = local if local.is_dir() else None

    start_watcher()
    iterm2.run_until_complete(lambda c: cmd_open(c, args))


if __name__ == "__main__":
    main()
