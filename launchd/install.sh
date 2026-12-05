#!/bin/zsh
# Install mgr's launchd agents into ~/Library/LaunchAgents (filling in __HOME__,
# which the repo leaves out) and (re)load them.
cd "${0:A:h}" || exit 1
for f in org.mgr.*.plist; do
  label=${f:r}
  sed "s|__HOME__|$HOME|g" "$f" > ~/Library/LaunchAgents/"$f"
  launchctl bootout gui/$(id -u)/"$label" 2>/dev/null
  launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/"$f" && echo "loaded $label"
done
