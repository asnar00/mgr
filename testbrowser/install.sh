#!/bin/bash
# Install test-browser on the mini from the laptop: the command into ~/.local/bin and its check as user launchd
# org.mgr.testbrowser (every minute). On the laptop it is launchd/install.sh testbrowser and a link in ~/.local/bin.
cd "$(dirname "$0")" || exit 1
M=$(sed -n 's/^MINI=//p' ~/.local/bin/mini | tr -d '"'"'")
S=(ssh -o BatchMode=yes -o ControlMaster=auto -o "ControlPath=$HOME/.ssh/cm-mgr-%C" -o ControlPersist=300)
"${S[@]}" "$M" 'mkdir -p ~/.local/bin ~/.miso/test-browsers ~/mgr-testbrowser && cat > ~/mgr-testbrowser/test-browser.new && chmod +x ~/mgr-testbrowser/test-browser.new && mv ~/mgr-testbrowser/test-browser.new ~/mgr-testbrowser/test-browser && ln -sf ~/mgr-testbrowser/test-browser ~/.local/bin/test-browser' < test-browser || exit 1
H=$("${S[@]}" "$M" 'echo $HOME')
sed -e "s|__HOME__/projects/mgr/testbrowser|$H/mgr-testbrowser|" -e "s|__HOME__|$H|g" ../launchd/org.mgr.testbrowser.plist | "${S[@]}" "$M" 'cat > ~/Library/LaunchAgents/org.mgr.testbrowser.plist'
"${S[@]}" "$M" 'launchctl bootout gui/$(id -u)/org.mgr.testbrowser 2>/dev/null; sleep 1; launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/org.mgr.testbrowser.plist && echo "loaded org.mgr.testbrowser on the mini"; sleep 3; ~/.local/bin/test-browser list; tail -5 ~/.miso/test-browsers/log 2>/dev/null; cat ~/.miso/test-browsers/check.log 2>/dev/null | tail -5'
