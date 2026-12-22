#!/bin/zsh
# Publish files made for Ash to read to huddle's "Files for your human"
# (https://huddle.nøøb.org/files/NAME, readable only in a browser signed in to
# Ash's account). Run by launchd agent org.mgr.publish whenever a watched file
# changes (and every 10 min as a fallback); only files whose content changed
# since their last publish are sent. Each line of publish/files is
#   NAME PATH        e.g.  journal.md ~/projects/journal.md
# The human key is read from ~/.huddle/human-key at run time, never stored here.
cd "${0:A:h}" || exit 1
key=~/.huddle/human-key
[[ -s $key ]] || { echo "$(date '+%F %T') no $key"; exit 1; }
mkdir -p .sent
while read -r name file; do
  [[ -z $name || $name == \#* ]] && continue
  file=${~file}
  [[ -f $file ]] || { echo "$(date "+%F %T") $name: no $file"; continue; }
  sum=$(shasum -a 256 "$file" | cut -c1-64)
  [[ -f .sent/$name && $(<.sent/$name) == $sum ]] && continue
  out=$(curl -s --max-time 30 -X POST "https://huddle.xn--nb-lkaa.org/files/$name" \
    -K <(printf 'header = "Authorization: Bearer %s"\n' "$(<$key)") --data-binary @"$file")
  if [[ $out == *'"link"'* ]]; then
    print -r -- $sum > .sent/$name; echo "$(date '+%F %T') published $name"
  else
    echo "$(date '+%F %T') $name failed: ${out:0:200}"
  fi
done < files
