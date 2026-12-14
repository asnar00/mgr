#!/bin/zsh
# Install mgr's launchd agents into ~/Library/LaunchAgents (filling in __HOME__,
# which the repo leaves out) and (re)load them.
#   install.sh            every agent except the opt-in ones
#   install.sh misod ...  just the named ones (org.mgr.<name>), opt-in ones included
# Opt-in: misod, the native miso app's daemon, installed only when Ash switches
# to the app (see miso/newapp.py).
cd "${0:A:h}" || exit 1
optin=(misod)
if (( $# )); then
  files=(${^@/#/org.mgr.}.plist)
else
  files=(org.mgr.*.plist(N))
  for o in $optin; do files=(${files:#org.mgr.$o.plist}); done
fi
for f in $files; do
  [[ -f $f ]] || { echo "no $f"; continue; }
  label=${f:r}
  [[ $label == org.mgr.misod ]] && mkdir -p ~/.miso  # its log goes there
  # lidwatch is Swift: build it first (the binary is gitignored)
  [[ $label == org.mgr.lidwatch ]] && { swiftc -O -o ../mobile/lidwatch ../mobile/lidwatch.swift || continue; }
  sed "s|__HOME__|$HOME|g" "$f" > ~/Library/LaunchAgents/"$f"
  launchctl bootout gui/$(id -u)/"$label" 2>/dev/null
  launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/"$f" && echo "loaded $label"
done
