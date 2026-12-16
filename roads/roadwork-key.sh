#!/bin/zsh
# Adds road-work feed keys to the ROADWORK_KEYS repository secret (Route-All/map-data), without echoing them.
#   zsh roads/roadwork-key.sh ctroads udot511 ak511 ncdot txdot_v4_2 nps vdot     then paste each key at its prompt
# Ids: ga511 ctroads udot511 la511 ak511 (Arcadis 511 sites), txdot_v4_2 vdot ncdot nysdot mdot_4 wydot ptc iltollway nps.
# penndot (PennDOT's RCRS service account) is pasted as user:password.
# Enter on an empty prompt skips that id. The keys are kept in ~/.config/routeall/roadwork-keys.json (mode 600), so each run
# sends the whole set; GitHub cannot be read back. If that file is missing, the secret would lose its earlier keys, so the
# helper asks before uploading a set it has just started.
set -euo pipefail
umask 077
(( $# )) || { echo "usage: roadwork-key.sh <feed id> [more ids]"; exit 1; }
f=~/.config/routeall/roadwork-keys.json
mkdir -p ${f:h}
fresh=0; [[ -f $f ]] || { echo '{}' > $f; fresh=1; }
chmod 600 $f
added=0
for id in "$@"; do
  read -rs "key?Key for $id (hidden, Enter to skip): "; echo
  [[ -n $key ]] || { echo "  skipped $id"; continue; }
  jq --arg id "$id" --arg k "$key" '.[$id] = $k' $f > $f.tmp || { rm -f $f.tmp; echo "could not write $f"; exit 1; }
  mv $f.tmp $f; added=$((added + 1))
done
(( added )) || { echo "No key entered; ROADWORK_KEYS left as it was."; exit 0; }
jq -e 'type == "object" and length > 0' $f > /dev/null || { echo "$f is not a JSON object of keys; not uploaded."; exit 1; }
if (( fresh )); then
  read -r "ok?$f was missing, so the secret will hold ONLY the keys entered now. Upload anyway? [y/N] "
  [[ $ok == [yY] ]] || { echo "Not uploaded."; exit 1; }
fi
gh secret set ROADWORK_KEYS -R Route-All/map-data < $f
echo "ROADWORK_KEYS now holds keys for: $(jq -r 'keys | join(", ")' $f)"
