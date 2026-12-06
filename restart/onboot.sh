#!/bin/zsh -l
# Run at login by launchd agent org.mgr.boot: work out why the Mac restarted
# (restart/diagnose.py -> restart/report.md), open iTerm2, and restore the desk
# with `desk --boot`, which starts each local chat with a prompt to restart its
# servers (and has mgr explain the restart). Only acts within 15 minutes of
# boot, so reloading the agent later does nothing; --force overrides.
cd "${0:A:h}" || exit 1
boot=$(/usr/sbin/sysctl -n kern.boottime | sed -E 's/^[{] sec = ([0-9]+).*/\1/')
if (( $(date +%s) - boot > 900 )) && [[ "$1" != --force ]]; then
  echo "$(date '+%F %T') not just after boot; nothing to do"; exit 0
fi
echo "$(date '+%F %T') boot: $(/usr/bin/python3 diagnose.py)"
# Per-project boot hooks: ~/projects/<name>/.mgr/onboot (executable) brings that
# project's servers back, logging to .mgr/onboot.log; an optional .mgr/health
# (exit 0 = up) is polled for up to 60 s so the desk doesn't load pages first.
hooks=()
for hook in ~/projects/*/.mgr/onboot(N); do
  [[ -x $hook ]] || continue
  dir=${hook:h:h}
  echo "$(date '+%F %T') hook: ${dir:t}"
  ( cd "$dir" && "$hook" >> "$dir/.mgr/onboot.log" 2>&1 & )
  hooks+=("$dir")
done
for dir in $hooks; do
  [[ -x $dir/.mgr/health ]] || continue
  for i in {1..30}; do (cd "$dir" && ./.mgr/health >/dev/null 2>&1) && break; sleep 2; done
  (cd "$dir" && ./.mgr/health >/dev/null 2>&1) && echo "$(date '+%F %T') healthy: ${dir:t}" || echo "$(date '+%F %T') NOT healthy after 60s: ${dir:t}"
done
open -ga iTerm
for i in {1..24}; do  # iTerm2's API takes a while to come up after login
  sleep 5
  if ~/projects/mgr/desk/desk --boot; then echo "$(date '+%F %T') desk restored"; exit 0; fi
done
echo "$(date '+%F %T') gave up waiting for iTerm2"; exit 1
