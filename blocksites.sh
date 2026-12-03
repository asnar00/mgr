#!/bin/zsh
# Block (or unblock) time-sink websites system-wide via /etc/hosts.
# Usage: sudo ./blocksites.sh          # apply block list
#        sudo ./blocksites.sh --off    # remove block list
set -e

SITES=(
  x.com www.x.com mobile.x.com api.x.com
  twitter.com www.twitter.com mobile.twitter.com api.twitter.com t.co
  reddit.com www.reddit.com old.reddit.com new.reddit.com
  m.reddit.com i.reddit.com np.reddit.com oauth.reddit.com
  redd.it i.redd.it v.redd.it preview.redd.it external-preview.redd.it
  youtube.com www.youtube.com m.youtube.com music.youtube.com youtu.be
)

HOSTS=/etc/hosts
BEGIN="# >>> mgr blocksites >>>"
END="# <<< mgr blocksites <<<"

if [[ $EUID -ne 0 ]]; then
  echo "Run with sudo." >&2; exit 1
fi

cp "$HOSTS" "$HOSTS.mgr-backup"

# Remove any existing block section
sed -i '' "/^$BEGIN\$/,/^$END\$/d" "$HOSTS"

if [[ "$1" != "--off" ]]; then
  {
    echo "$BEGIN"
    for s in $SITES; do
      printf '0.0.0.0\t%s\n' "$s"
      printf '::\t%s\n' "$s"
    done
    echo "$END"
  } >> "$HOSTS"
  echo "Blocked ${#SITES} hostnames."
else
  echo "Block list removed."
fi

dscacheutil -flushcache
killall -HUP mDNSResponder 2>/dev/null || true
echo "DNS cache flushed. Restart your browser if pages still load."
