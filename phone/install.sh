#!/bin/bash
# Installs hop cards on the phone (phone/server.py): the server on the mini under launchd (org.mgr.hops, port 8095,
# behind the doorman as miso.nøøb.org) and the laptop's sync loop (org.mgr.hops-sync). Run from the laptop.
#   install.sh           both sides (makes ~/.secrets/hops-key on both machines if it isn't there; never prints it)
#   install.sh --check   say what is running, change nothing
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
MINI="$HOME/.local/bin/mini"
if [ "$1" = "--check" ]; then
  "$MINI" 'launchctl list org.mgr.hops 2>/dev/null | grep -E "PID|LastExit"; curl -s -m 5 localhost:8095/health; echo; tail -3 ~/hops-phone/server.log 2>/dev/null' 2>&1 | grep -v Pseudo
  launchctl list org.mgr.hops-sync 2>/dev/null | grep -E "PID|LastExit" || echo "laptop: org.mgr.hops-sync not loaded"
  tail -3 "$HERE/sync.log" 2>/dev/null
  exit 0
fi
# the key the laptop shows the mini: made once here, copied there, never on a command line
if [ ! -s "$HOME/.secrets/hops-key" ]; then (umask 077; openssl rand -hex 32 > "$HOME/.secrets/hops-key"); fi
"$MINI" 'mkdir -p ~/hops-phone/app ~/.secrets && chmod 700 ~/.secrets ~/hops-phone' 2>&1 | grep -v Pseudo || true
"$MINI" 'umask 077; cat > ~/.secrets/hops-key' < "$HOME/.secrets/hops-key" 2>&1 | grep -v Pseudo || true
"$HERE/../mini-put.sh" "$HERE/server.py" "$HERE/app.html" "$HERE/sw.js" $( [ -f "$HERE/auth_id.py" ] && echo "$HERE/auth_id.py" ) hops-phone/app
"$MINI" 'cat > ~/Library/LaunchAgents/org.mgr.hops.plist' < "$HERE/org.mgr.hops.plist" 2>&1 | grep -v Pseudo || true
"$MINI" 'sed -i "" "s|__HOME__|$HOME|g" ~/Library/LaunchAgents/org.mgr.hops.plist; launchctl bootout gui/$(id -u)/org.mgr.hops 2>/dev/null; sleep 1; launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/org.mgr.hops.plist && echo "loaded org.mgr.hops on the mini"' 2>&1 | grep -v Pseudo
sed "s|__MGR__|$HERE/..|g; s|__HOME__|$HOME|g" "$HERE/org.mgr.hops-sync.plist" > "$HOME/Library/LaunchAgents/org.mgr.hops-sync.plist"
launchctl bootout "gui/$(id -u)/org.mgr.hops-sync" 2>/dev/null || true
sleep 1
launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/org.mgr.hops-sync.plist" && echo "loaded org.mgr.hops-sync on the laptop"
