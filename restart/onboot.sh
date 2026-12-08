#!/bin/zsh -l
# Run at login by launchd agent org.mgr.boot: work out why the Mac restarted
# (restart/diagnose.py -> restart/report.md), open iTerm2, and restore the miso
# with `miso --boot`, which starts each local chat with a prompt to restart its
# servers (and has mgr explain the restart). With the opt-in ~/.miso/boot it
# also starts the native miso app (and its daemon) for the projects in it. Runs
# once per boot, however long after the boot the login comes (on 2026-12-07 Ash
# logged in two hours after a restart and a 15-minute window skipped everything);
# reloading the agent later in the same boot does nothing. --force overrides.
cd "${0:A:h}" || exit 1
boot=$(/usr/sbin/sysctl -n kern.boottime | sed -E 's/^[{] sec = ([0-9]+).*/\1/')
# once per boot: reloading the agent later (e.g. after editing its plist) must not redo it
[[ -f .done-boot && $(<.done-boot) == $boot && "$1" != --force ]] && { echo "$(date '+%F %T') already ran for this boot"; exit 0; }
echo $boot > .done-boot
echo "$(date '+%F %T') boot: $(/usr/bin/python3 diagnose.py)"
# Each local chat's one-shot boot prompt, read by miso/claude-start. Written now,
# because iTerm2 may restore its windows (and start the chats) at any moment.
~/projects/mgr/miso/miso --write-prompts && echo "$(date '+%F %T') prompts written"
# Per-project boot hooks: ~/projects/<name>/.mgr/onboot (executable) brings that
# project's servers back, logging to .mgr/onboot.log; an optional .mgr/health
# (exit 0 = up) is polled for up to 60 s so the miso doesn't load pages first.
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
# The native miso app (~/projects/miso), only while the opt-in file
# ${MISO_HOME:-~/.miso}/boot exists (its first line, if any, is the app bundle;
# default /Applications/miso.app; see miso/newapp.py): make sure its daemon misod
# is up (launchd agent org.mgr.misod if loaded, else the binary), then open the
# app. Its projects' restart prompts are already in $MISO_HOME/prompts (written by
# --write-prompts above), and `miso --boot` below leaves those projects out.
newapp=(/usr/bin/python3 ${0:A:h:h}/miso/newapp.py)
if $newapp boot-enabled; then
  misohome=${MISO_HOME:-$HOME/.miso}
  if ! $newapp healthy; then
    misod=${MISOD:-$HOME/projects/miso/target/release/misod}
    if launchctl print gui/$(id -u)/org.mgr.misod >/dev/null 2>&1; then
      launchctl kickstart gui/$(id -u)/org.mgr.misod
    elif [[ -x $misod ]]; then
      mkdir -p $misohome
      ( nohup $misod >> $misohome/misod.log 2>&1 & )
    else
      echo "$(date '+%F %T') miso app: no misod (org.mgr.misod not loaded, no $misod)"
    fi
    for i in {1..20}; do $newapp healthy && break; sleep 1; done
  fi
  $newapp healthy && echo "$(date '+%F %T') miso app: misod up" || echo "$(date '+%F %T') miso app: misod NOT answering"
  app=$($newapp app)
  open -a "$app" && echo "$(date '+%F %T') miso app: opened $app" || echo "$(date '+%F %T') miso app: could not open $app"
fi
open -ga iTerm
for i in {1..24}; do  # iTerm2's API takes a while to come up after login
  sleep 5
  if ~/projects/mgr/miso/miso --boot; then
    echo "$(date '+%F %T') miso restored"
    sleep 120  # servers started by hooks must still be up a couple of minutes later
    for dir in $hooks; do
      [[ -x $dir/.mgr/health ]] || continue
      (cd "$dir" && ./.mgr/health >/dev/null 2>&1) && echo "$(date '+%F %T') still healthy: ${dir:t}" \
        || echo "$(date '+%F %T') NOT healthy 2 min after restore: ${dir:t}"
    done
    exit 0
  fi
done
echo "$(date '+%F %T') gave up waiting for iTerm2"; exit 1
