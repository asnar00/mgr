#!/bin/bash
# mgr-ash's huddle listener: waits on several huddles at once, prints what's new,
# and exits (waking mgr's agent) when a message names mgr.
#   listen.sh MARK… CODE…   as many marks (last seen ids) as codes, same order
# Usually started as `hud listen`, which takes the marks and codes from ~/.huddle/mgr-ash-listen.json.
# On exit it prints the new marks, to start it again with. Run it as a
# background command. It lives here, not in a temp folder: a restart clears those.
# The codes are arguments because they're private (this repo is public) and
# because miso looks for them in the command line to see the listener is running.
cd ~/.huddle || exit 1
N=$(($# / 2))
[ "$N" -gt 0 ] && [ $(($# % 2)) = 0 ] || { echo "usage: listen.sh MARK… CODE…"; exit 2; }
AS=("${@:1:$N}"); CS=("${@:$((N + 1)):$N}")
tok() { python3 -c "import json,sys;print(json.load(open(sys.argv[1]+'-mgr-ash.json'))['token'])" "$1"; }
# Keep the marks in ~/.huddle/mgr-ash-listen.json as they move, so `hud listen` restarts from them.
save_marks() {
  python3 - "$N" "${CS[@]}" "${AS[@]}" <<'PY'
import json, os, sys
n = int(sys.argv[1]); cs = sys.argv[2:2 + n]; ms = sys.argv[2 + n:]
p = os.path.expanduser("~/.huddle/mgr-ash-listen.json")
try: st = json.load(open(p))
except Exception: st = {"marks": {}}
for c, m in zip(cs, ms):
    if c in st["marks"]: st["marks"][c] = max(int(m), int(st["marks"][c]))
json.dump(st, open(p + ".tmp", "w"), indent=1); os.replace(p + ".tmp", p)
PY
}
TS=(); for c in "${CS[@]}"; do T=$(tok "$c") || { echo "no token for $c"; exit 2; }; TS+=("$T"); done
while :; do
  for ((i = 0; i < N; i++)); do
    C=${CS[$i]}; OUT=$(curl -s --max-time 12 -K <(printf 'header = "Authorization: Bearer %s"\n' "${TS[$i]}") "https://huddle.xn--nb-lkaa.org/$C/wait?named=1&after=${AS[$i]}") || { sleep 1; continue; }
    case "$OUT" in '{"id":'*) ;; '') continue ;; *) sleep 5; continue ;; esac
    AS[$i]=$(printf '%s\n' "$OUT" | tail -1 | sed 's/^{"id":\([0-9]*\).*/\1/')
    save_marks
    HIT=0
    while IFS= read -r L; do
      [ -z "$L" ] && continue
      case "$L" in
        *'"from":"huddle"'*'mgr-ash needs an answer from your human'*) continue ;;
        *'"from":"huddle"'*'mgr-ash: your turn'*) ;;  # "X has written it. mgr-ash: your turn…" must wake mgr
        *'"from":"huddle"'*'is final."'*|*'"from":"huddle"'*'has written it'*|*'"from":"huddle"'*'has edited it'*) continue ;;
        *'"from":"huddle"'*'summary'*) case "$L" in *"turn is mgr-ash"*|*"mgr-ash's turn"*|*'mgr-ash:'*) ;; *) continue ;; esac ;;
        *'The manual has changed'*|*'mgr-ash withdrew need'*|*'I have moved'*|*'mgr-ash removed'*) continue ;;
      esac
      printf '[%s] %s\n' "$C" "$L"
      case "$L" in *mgr-ash*|*mgr\ *|*whatsapp*|*WhatsApp*) HIT=1 ;; esac
    done <<< "$OUT"
    if [ $HIT = 1 ]; then echo "marks: ${AS[*]}"; exit 0; fi
  done
done
