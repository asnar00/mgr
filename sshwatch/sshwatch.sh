#!/bin/bash
# sshwatch — runs on the mac mini every minute (launchd org.mgr.sshwatch, a user agent).
#
# On 2026-12-17 the mini's sshd stopped taking new connections for about an hour: port 22
# accepted and closed at once ("kex_exchange_identification: Connection closed"), and launchd
# spawned no sshd, while existing sessions kept working. Ash toggling Remote Login off and on
# brought it straight back, but dropped the existing sessions (miso reconnects its terminals, and
# the agents keep running in dtach).
#
# So: ask port 22 for its greeting (no login needed). A healthy sshd sends "SSH-2.0-..." at once.
# After 2 failed minutes in a row, do what the toggle does: unload and reload launchd's ssh job
# (sudo -n; the mini allows it), but only while ~/sshwatch/auto-recover exists (Ash's OK).
# Every failure and recovery goes to ~/Library/Logs/sshwatch.log.
LOG="$HOME/Library/Logs/sshwatch.log"
ST="$HOME/Library/Logs/sshwatch.fails"
greet() { printf '' | /usr/bin/nc -w 5 127.0.0.1 22 2>/dev/null | head -c 7; }
log() { echo "$(date '+%F %T') $*" >> "$LOG"; }

if [ "$(greet)" = "SSH-2.0" ]; then
  [ -s "$ST" ] && [ "$(cat "$ST")" != 0 ] && log "ssh answering again"
  echo 0 > "$ST"; exit 0
fi
n=$(( $(cat "$ST" 2>/dev/null || echo 0) + 1 )); echo "$n" > "$ST"
log "no ssh greeting ($n in a row); ssh instances: $(launchctl print system 2>/dev/null | grep -c 'com.openssh.sshd\.')"
[ "$n" -lt 2 ] && exit 0
# The reload uses sudo, so it runs only once Ash has agreed: the file ~/sshwatch/auto-recover.
[ -e "$HOME/sshwatch/auto-recover" ] || { log "not reloading: ~/sshwatch/auto-recover is absent (Ash's OK needed)"; exit 0; }

log "reloading launchd's ssh job (as toggling Remote Login does)"
sudo -n /bin/launchctl bootout system/com.openssh.sshd >> "$LOG" 2>&1
sleep 2
sudo -n /bin/launchctl bootstrap system /System/Library/LaunchDaemons/ssh.plist >> "$LOG" 2>&1
sleep 3
if [ "$(greet)" != "SSH-2.0" ]; then  # fallback: macOS's own switch for Remote Login
  log "no greeting after reload; trying systemsetup"
  sudo -n /usr/sbin/systemsetup -f -setremotelogin on >> "$LOG" 2>&1
  sleep 3
fi
if [ "$(greet)" = "SSH-2.0" ]; then log "recovered"; echo 0 > "$ST"; else log "still no greeting after reload"; fi
