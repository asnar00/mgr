# Wouldn't it be nice if…

Ideas parked for later.

## Tabs inside desk browser panes (2026-12-03)

*Tried and reverted (2026-12-03): giving each chat its own docked Chrome window (`desk <project> --chrome`, `desk migrate chrome`) gave real tabs, but losing the single window was worse. Desk stays on WebKit.*

**Want:** in a `desk` chat tab, the right-hand browser pane holds its own tabs. Links that open new tabs (from the chat or from a page) go there, and the chat on the left stays put.

**Now:** iTerm2 browser panes show one page each. The desk watcher catches each new tab a link opens and loads the page into the pane in place of the current one. The back button still works, but the new tab briefly flashes on screen.

**Options:**
- Feature request to iTerm2 (`gnachman/iTerm2` issue tracker): "tabs within a browser pane", using the agent-chat + browser layout as the reason for it. Cheapest; its author responds to requests.
- Patch iTerm2 ourselves (GPL). Check first that the signed iTermBrowserPlugin loads into a self-signed build. Cost: a big codebase, and we'd have to keep the patch working on every iTerm2 release.

## Chrome engine in the desk (2026-12-03)

**Want:** the single-window desk, but with Chromium (everything is tested in Chrome) and sub-tabs.

**Options considered:**
- Fork iTerm2 to embed Chromium (CEF). Rejected: very large, and it would have to be kept working on every iTerm2 release.
- Our own Electron desk app: xterm.js terminals on the left, Chromium tabs on the right, reusing `show`, dtach and the saved pages. A few hundred lines. Parked: making our pages work in WebKit comes first.
