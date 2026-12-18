#!/bin/bash
# mini-put.sh FILE... DEST: copy files from the laptop into a folder on the mini.
# DEST is relative to the mini's home folder (e.g. unseen/tracks), and is made if missing.
# The mini's address is read from ~/.local/bin/mini, so callers never hold it. It shares
# mgr's one ssh connection (~/.ssh/cm-mgr-%C), so it adds no new sshd starts on the mini.
# Files are written under a temporary name and renamed when complete, so a reader on the
# mini never sees half a file. Exit status 0 means every file is there.
set -euo pipefail
[ $# -ge 2 ] || { echo "usage: mini-put.sh FILE... DEST (DEST relative to the mini's home)" >&2; exit 2; }
MINI=$(sed -n 's/^MINI=//p' "$HOME/.local/bin/mini")
[ -n "$MINI" ] || { echo "mini-put: no MINI= line in ~/.local/bin/mini" >&2; exit 1; }
DEST=${!#}
case "$DEST" in /*|*..*) echo "mini-put: DEST must be relative to the mini's home, without .." >&2; exit 2 ;; esac
SSH="ssh -o ControlMaster=auto -o ControlPath=$HOME/.ssh/cm-mgr-%C -o ControlPersist=600 -o ConnectTimeout=10"
$SSH "$MINI" "mkdir -p \"\$HOME/$DEST\""
rsync -a --partial-dir=.mini-put-partial --delay-updates -e "$SSH" "${@:1:$#-1}" "$MINI:$DEST/"
