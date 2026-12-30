#!/bin/bash
# Runs on the mini (installed as ~/mgr-agents/start.sh): starts an agent again in its own dtach terminal when
# alert/watch.py has seen it not running for 3 minutes. Nothing else on the mini starts a dead agent (the waker
# only types into sessions that are running; miso-ash, forum #1182). It types into the terminal's shell, so it
# does nothing unless that shell is idle (no claude under it). Usage: start.sh NAME  (a name in ~/mgr-agents/expected)
name="$1"
grep -qx "$name" "$HOME/mgr-agents/expected" || { echo "not an expected agent: $name"; exit 1; }
sock="$HOME/.dtach/$name.sock"
[ -S "$sock" ] || { echo "no terminal for $name"; exit 1; }
for d in $(pgrep -f "dtach -A .*/\.dtach/$name\.sock"); do
  for c in $(pgrep -P "$d"); do
    for g in "$c" $(pgrep -P "$c"); do
      ps -o command= -p "$g" 2>/dev/null | grep -q "^claude " && { echo "$name is running"; exit 0; }
    done
  done
done
printf '%s\r' 'source ~/.zshenv' | dtach -p "$sock"; sleep 1
printf '%s' 'claude --model claude-opus-5-6 --continue --dangerously-skip-permissions "mgr'"'"'s watcher: your session on the mini was not running, so it was started again. Read what you missed in your huddles, people first, answer what needs you, check your servers, and tell the forum in one line that you are back and why you stopped, if you can tell."' | dtach -p "$sock"
sleep 0.5; printf '\r' | dtach -p "$sock"
echo "started $name"
