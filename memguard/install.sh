#!/bin/bash
# Install memguard on the mini from the laptop: copies memguard.py to ~/memguard/ there and loads launchd
# org.mgr.memguard (a user agent, KeepAlive). The mini's address comes from ~/.local/bin/mini.
#   install.sh           install or update, and restart it
#   install.sh --check   only run `memguard.py --check` there with this copy (changes nothing but the copied file)
cd "$(dirname "$0")" || exit 1
M=$(sed -n 's/^MINI=//p' ~/.local/bin/mini | tr -d '"'"'")
S=(ssh -o BatchMode=yes -o ControlMaster=auto -o "ControlPath=$HOME/.ssh/cm-mgr-%C" -o ControlPersist=300)
"${S[@]}" "$M" 'mkdir -p ~/memguard' || exit 1
if [ "$1" = "--check" ]; then
  "${S[@]}" "$M" 'cat > ~/memguard/memguard.check.py && /usr/bin/python3 ~/memguard/memguard.check.py --check' < memguard.py
  exit $?
fi
"${S[@]}" "$M" 'cat > ~/memguard/memguard.py.new && mv ~/memguard/memguard.py.new ~/memguard/memguard.py && chmod +x ~/memguard/memguard.py' < memguard.py || exit 1
H=$("${S[@]}" "$M" 'echo $HOME')
sed "s|__HOME__|$H|g" org.mgr.memguard.plist | "${S[@]}" "$M" 'cat > ~/Library/LaunchAgents/org.mgr.memguard.plist'
"${S[@]}" "$M" 'launchctl bootout gui/$(id -u)/org.mgr.memguard 2>/dev/null; sleep 1; launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/org.mgr.memguard.plist && echo "loaded org.mgr.memguard on the mini"; sleep 2; launchctl list | grep org.mgr.memguard; tail -2 ~/memguard/memguard.log'
