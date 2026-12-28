#!/bin/bash
# The mini's listener for every agent there (Ash, 2026-12-28): miso's waker (miso-ash's ~/.local/bin/miso-waker on the
# mini, built from ~/projects/miso) run by launchd as org.mgr.waker, so no agent's hearing depends on a background
# command Claude Code can stop. It waits on huddle for all the mini's agents and types wakes into their dtach sessions.
#   install.sh            serve every agent
#   install.sh NAME       serve only that one (MISO_ONLY), for a first trial
cd "$(dirname "$0")" || exit 1
M=$(sed -n 's/^MINI=//p' ~/.local/bin/mini | tr -d '"'"'")
S=(ssh -o BatchMode=yes -o ControlMaster=auto -o "ControlPath=$HOME/.ssh/cm-mgr-%C" -o ControlPersist=300)
"${S[@]}" "$M" 'test -f ~/.local/bin/miso-waker' || { echo "no miso-waker on the mini"; exit 1; }
H=$("${S[@]}" "$M" 'echo $HOME')
ONLY=""; [ -n "$1" ] && ONLY="<key>MISO_ONLY</key><string>$1</string>"
sed -e "s|__HOME__|$H|g" -e "s|__ONLY__|$ONLY|" org.mgr.waker.plist | "${S[@]}" "$M" 'cat > ~/Library/LaunchAgents/org.mgr.waker.plist'
"${S[@]}" "$M" 'launchctl bootout gui/$(id -u)/org.mgr.waker 2>/dev/null; sleep 1; launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/org.mgr.waker.plist && echo "loaded org.mgr.waker on the mini"; sleep 8; launchctl list | grep org.mgr.waker; tail -6 ~/.miso/waker.log | cut -c1-220'
