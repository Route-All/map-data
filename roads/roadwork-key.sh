#!/bin/zsh
# Adds one road-work feed key to the ROADWORK_KEYS repository secret (Route-All/map-data), without echoing it.
#   zsh roads/roadwork-key.sh ga511        then paste the key at the prompt
# Ids: ga511 pa511 ctroads udot511 la511 ak511 (Arcadis 511 sites), txdot_v4_2 vdot ncdot nysdot mdot_4 wydot ptc iltollway nps.
# The keys are kept in ~/.config/routeall/roadwork-keys.json (mode 600) so each run sends the whole set; GitHub cannot be read back.
set -euo pipefail
id=${1:?usage: roadwork-key.sh <feed id>}
f=~/.config/routeall/roadwork-keys.json
mkdir -p ${f:h}; [[ -f $f ]] || echo '{}' > $f; chmod 600 $f
read -rs "key?Key for $id (hidden): "; echo
[[ -n $key ]] || { echo "no key entered"; exit 1; }
jq --arg id "$id" --arg k "$key" '.[$id] = $k' $f > $f.tmp && mv $f.tmp $f && chmod 600 $f
gh secret set ROADWORK_KEYS -R Route-All/map-data < $f
echo "ROADWORK_KEYS now holds keys for: $(jq -r 'keys | join(", ")' $f)"
