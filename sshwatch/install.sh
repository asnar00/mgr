#!/bin/bash
# Install sshwatch on the mini from the laptop: copies sshwatch.sh to ~/sshwatch/ there and
# loads launchd org.mgr.sshwatch (a user agent). The mini's address comes from ~/.local/bin/mini.
cd "$(dirname "$0")" || exit 1
M=$(sed -n 's/^MINI=//p' ~/.local/bin/mini | tr -d '"'"'")
S=(ssh -o BatchMode=yes -o ControlMaster=auto -o "ControlPath=$HOME/.ssh/cm-mgr-%C" -o ControlPersist=300)
"${S[@]}" "$M" 'mkdir -p ~/sshwatch ~/Library/Logs' || exit 1
"${S[@]}" "$M" 'cat > ~/sshwatch/sshwatch.sh && chmod +x ~/sshwatch/sshwatch.sh' < sshwatch.sh || exit 1
H=$("${S[@]}" "$M" 'echo $HOME')
sed "s|__HOME__|$H|g" org.mgr.sshwatch.plist | "${S[@]}" "$M" 'cat > ~/Library/LaunchAgents/org.mgr.sshwatch.plist'
"${S[@]}" "$M" 'launchctl bootout gui/$(id -u)/org.mgr.sshwatch 2>/dev/null; launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/org.mgr.sshwatch.plist && echo "loaded org.mgr.sshwatch on the mini"'
