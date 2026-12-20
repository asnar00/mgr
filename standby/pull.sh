#!/bin/bash
# standby/pull.sh: keep the laptop's standby huddle current (Ash, 2026-12-20: "a local huddle server on the
# laptop that can take over if connection to the mini fails ... we keep it up-to-date using scripts, so no
# extra tokens burnt"; his go for the key copy the same day). Run every minute by launchd org.mgr.standby.
#
# What it copies, as huddle-ash said (forum #704): a consistent copy of huddle.db (sqlite3 .backup on the mini,
# never the raw file: it's in WAL mode), huddle.key (it locks everything in the db), media/, and the small side
# files require-accounts, alerts.json, nudges.json; plus huddle's code. Never the WhatsApp bridge's files
# (baileys-auth.db, whatsapp*, walink-*): two sessions of one WhatsApp account get it banned. Never send-email:
# a standby must not send sign-in mail.
#
# Into ~/.huddle-standby (mode 700): data/ and code/. Nothing here starts the standby; that's failover's job.
# Over mgr's shared ssh connection; the mini's address is read from ~/.local/bin/mini.
set -euo pipefail
MINI=$(sed -n 's/^MINI=//p' "$HOME/.local/bin/mini")
[ -n "$MINI" ] || { echo "standby: no MINI= line in ~/.local/bin/mini" >&2; exit 1; }
SSH="ssh -o ControlMaster=auto -o ControlPath=$HOME/.ssh/cm-mgr-%C -o ControlPersist=600 -o ConnectTimeout=10 -o BatchMode=yes"
mkdir -p "$HOME/.huddle-standby/data" "$HOME/.huddle-standby/code"
chmod 700 "$HOME/.huddle-standby"
tmutil addexclusion "$HOME/.huddle-standby" >/dev/null 2>&1 || true
# 1. a consistent copy of the database, made on the mini into a folder of its own
$SSH "$MINI" 'mkdir -p ~/.huddle-standby-out && chmod 700 ~/.huddle-standby-out && cd ~/Library/Application\ Support/huddle && sqlite3 huddle.db ".backup $HOME/.huddle-standby-out/huddle.db.new" && mv -f ~/.huddle-standby-out/huddle.db.new ~/.huddle-standby-out/huddle.db'
# 2. pull it, the key and the side files (renamed into place only when complete)
rsync -a --delay-updates -e "$SSH" "$MINI:.huddle-standby-out/huddle.db" "$HOME/.huddle-standby/data/"
# the key: made once and never changed, so only compared (huddle-ash, #757). It lives where it does on the mini
# (folder 700, file 600), never printed or logged, kept out of Time Machine. A mismatch is reported, not overwritten.
KEYDIR="$HOME/Library/Application Support/huddle"
mkdir -p "$KEYDIR" && chmod 700 "$KEYDIR"
if [ ! -s "$KEYDIR/huddle.key" ]; then
  (umask 077; rsync -a -e "$SSH" "$MINI:Library/Application\\ Support/huddle/huddle.key" "$KEYDIR/")
  chmod 600 "$KEYDIR/huddle.key"
  tmutil addexclusion "$KEYDIR" >/dev/null 2>&1 || true
  echo "$(date -u +%FT%TZ) key copied"
else
  theirs=$($SSH "$MINI" 'shasum -a 256 < ~/Library/Application\ Support/huddle/huddle.key' | cut -c1-64)
  mine=$(shasum -a 256 < "$KEYDIR/huddle.key" | cut -c1-64)
  [ "$theirs" = "$mine" ] || { echo "$(date -u +%FT%TZ) KEY MISMATCH: the mini's huddle.key differs from the laptop's copy; not overwritten, tell huddle-ash" >&2; : > "$HOME/.huddle-standby/key-mismatch"; }
fi
rsync -a --delay-updates -e "$SSH" \
  "$MINI:Library/Application\\ Support/huddle/require-accounts" \
  "$MINI:Library/Application\\ Support/huddle/alerts.json" \
  "$MINI:Library/Application\\ Support/huddle/nudges.json" \
  "$HOME/.huddle-standby/data/"
# 3. media (large, incremental) and the code
rsync -a --delete --delay-updates -e "$SSH" "$MINI:Library/Application\\ Support/huddle/media/" "$HOME/.huddle-standby/data/media/"
rsync -a --delete --delay-updates --exclude node_modules -e "$SSH" "$MINI:huddle/" "$HOME/.huddle-standby/code/"
date -u +%Y-%m-%dT%H:%M:%SZ > "$HOME/.huddle-standby/pulled"
