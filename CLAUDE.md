# mgr — managing this Mac (and the mac mini)

System management tasks run from here. Contents:

- `dash/`: the system dashboard, http://localhost:8700 (launchd agent `org.mgr.dash`, log in `dash/server.log`). Standard-library Python. To put something new on the dashboard, add an `@panel` function to `dash/server.py` (see its docstring for the return format; pass `every=` for slow checks), then restart the agent: `launchctl kickstart -k gui/$(id -u)/org.mgr.dash`.
- `desk/`: the iTerm2 chat + browser layout. Each chat tab has the chat on the left and iTerm2 (WebKit) browser panes on the right. Pages must work in WebKit (Safari's engine), not just Chrome. `--chrome` (and `desk migrate chrome|webkit`) gives a chat a docked Chrome window instead (`desk/chrome.py`); tried and set aside. `desk` on its own restores the saved desk (chats in order, pages, selected tab; layout saved by the watcher to `desk/session.json`). `desk <project> [url…]` opens or switches to a chat, running locally if `~/projects/<project>` exists, otherwise on the mini in dtach. `desk gather` pulls tabs dragged out into their own windows back into the desk window. `show <url>` loads a page in the chat's browser pane. Every chat's pages are blanked while its tab is hidden, by default (two WebGPU pages at once hung the GPU and froze the Mac on 2026-12-03); `desk pause <chat> off` exempts a chat with no heavy GPU work (mgr, msg, huddle are exempt); settings in `desk/settings.json`, paused page served by the dashboard at `/paused`. The watcher is launchd agent `org.mgr.desk-watch` (log in `desk/watch.log`). The mini side is `~/.local/bin/{deskattach,show}` there, and `~/.local/bin/mini --chat` here.
- `launchd/org.mgr.awake.plist` (symlinked into `~/Library/LaunchAgents`): runs `caffeinate -i` so the Mac never idle-sleeps and local claude sessions keep running; the display can still sleep. Closing the lid still sleeps it.
- `blocksites.sh`: blocks time-sink sites in `/etc/hosts`. It needs sudo, so the user runs it: `! sudo ~/projects/mgr/blocksites.sh [--off]`.
- `wibni.md`: parked "wouldn't it be nice if" ideas.

iTerm2 usually has live claude agents running. Never restart iTerm2, and never touch sessions you didn't create.

This repo is public (github.com/asnar00/mgr): commit and push freely, but never commit addresses, usernames, passwords or other private details. The mini's address lives only in `~/.local/bin/mini`, and the dashboard reads it from there.
