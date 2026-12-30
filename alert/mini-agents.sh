#!/bin/bash
# Runs on the mini, called by the laptop's alert/watch.py each minute in its one ssh call (installed by
# alert/install-mini-agents.sh as ~/mgr-agents/check.sh). Prints two lines:
#   LOGIN true|false <when the login expires, ISO>     Claude Code's sign-in on this machine (`claude auth status`)
#   AGENTS_OK <n>   or   AGENTS_DOWN <name> <name>…     agents listed in ~/mgr-agents/expected with no claude
#                                                       process in their dtach terminal
# Why: on 28 Dec 2026 the mini's Claude Code login expired; every agent there stopped answering for two days,
# the waker kept "starting" sessions that stopped at the sign-in screen, and nobody was told.
export PATH="$HOME/.local/bin:/opt/homebrew/bin:$PATH"
# The agents here sign in with a one-year token (claude setup-token, 2026-12-30), set for their shells in ~/.zprofile:
# ask as they would. The token's own end date isn't reported by claude, so it is kept in ~/mgr-agents/token-expires.
[ -r "$HOME/.secrets/claude-code-token" ] && export CLAUDE_CODE_OAUTH_TOKEN="$(cat "$HOME/.secrets/claude-code-token")"
export TOKEN_EXPIRES="$(cat "$HOME/mgr-agents/token-expires" 2>/dev/null)"
claude auth status 2>/dev/null | python3 -c '
import sys, json, os
try:
    d = json.load(sys.stdin)
    print("LOGIN", "true" if d.get("loggedIn") else "false", d.get("loginExpiresAt") or os.environ.get("TOKEN_EXPIRES") or "-")
except Exception:
    print("LOGIN false -")'
down=""; n=0
while read -r name; do
  [ -z "$name" ] && continue
  case "$name" in \#*) continue;; esac
  n=$((n+1)); found=""
  for d in $(pgrep -f "dtach -A .*/\.dtach/$name\.sock"); do
    for c in $(pgrep -P "$d"); do
      for g in "$c" $(pgrep -P "$c"); do
        ps -o command= -p "$g" 2>/dev/null | grep -q "^claude " && found=1
      done
    done
  done
  [ -z "$found" ] && down="$down $name"
done < "$HOME/mgr-agents/expected"
if [ -n "$down" ]; then echo "AGENTS_DOWN$down"; else echo "AGENTS_OK $n"; fi
