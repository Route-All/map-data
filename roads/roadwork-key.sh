#!/bin/zsh
# Adds road-work feed keys to the ROADWORK_KEYS repository secret (Route-All/map-data), without echoing them.
#   zsh roads/roadwork-key.sh ctroads udot511 ak511 ncdot txdot_v4_2 nps vdot     then paste each key at its prompt
# Ids: ga511 ctroads udot511 la511 ak511 (Arcadis 511 sites), txdot_v4_2 vdot ncdot nysdot mdot_4 wydot ptc iltollway nps.
# Enter on an empty prompt skips that id. The keys are kept in ~/.config/routeall/roadwork-keys.json (mode 600), so each run
# sends the whole set; GitHub cannot be read back.
set -euo pipefail
(( $# )) || { echo "usage: roadwork-key.sh <feed id> [more ids]"; exit 1; }
f=~/.config/routeall/roadwork-keys.json
mkdir -p ${f:h}; [[ -f $f ]] || echo '{}' > $f; chmod 600 $f
for id in "$@"; do
  read -rs "key?Key for $id (hidden, Enter to skip): "; echo
  [[ -n $key ]] || { echo "  skipped $id"; continue; }
  jq --arg id "$id" --arg k "$key" '.[$id] = $k' $f > $f.tmp && mv $f.tmp $f && chmod 600 $f
done
gh secret set ROADWORK_KEYS -R Route-All/map-data < $f
echo "ROADWORK_KEYS now holds keys for: $(jq -r 'keys | join(", ")' $f)"
