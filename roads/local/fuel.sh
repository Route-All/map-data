#!/bin/bash
# Weekly fuel prices from a Mac, because EIA refuses GitHub's machines (2026-12-31: the same request, same code, answered from
# a Mac and was refused on GitHub with "Access Denied"). The same three steps as .github/workflows/fuel.yml: fetch, publish, check.
#
#   roads/local/fuel.sh            run by ~/Library/LaunchAgents/app.routeall.fuel.plist on Tuesdays (roads/local/README.md)
#
# Secrets come from the login Keychain and are never printed:
#   routeall.eia          the EIA API key       (security add-generic-password -s routeall.eia -a routeall -w)
#   milo.ra.cloudflare    Milo's Cloudflare API token (Workers R2 Storage: Edit). R2's S3 keys are derived from it as
#                         app/scripts/route-validation/prod.mjs does: key id = the token's id, secret = sha256(token).
# Or set EIA_API_KEY / R2_S3_ENDPOINT / R2_ACCESS_KEY_ID / R2_SECRET_ACCESS_KEY in the environment.
# A week EIA has not fully published fails before any upload, so phones keep last week's prices, as on GitHub.
set -euo pipefail
ACCOUNT=2bb088d71c71d61aa375125dde1155a0   # docs/operations/ROADS.md (app)
key() { security find-generic-password -s "$1" -w 2>/dev/null; }

: "${EIA_API_KEY:=$(key routeall.eia || true)}"
[ -n "$EIA_API_KEY" ] || { echo "fuel: no EIA key (Keychain routeall.eia)"; exit 1; }
if [ -z "${R2_ACCESS_KEY_ID:-}" ]; then
  tok=$(key milo.ra.cloudflare) || { echo "fuel: no Cloudflare token (Keychain milo.ra.cloudflare)"; exit 1; }
  R2_ACCESS_KEY_ID=$(curl -fsS -H "Authorization: Bearer $tok" "https://api.cloudflare.com/client/v4/accounts/$ACCOUNT/tokens/verify" \
    | node -p "JSON.parse(require('fs').readFileSync(0)).result?.id ?? ''")
  [ -n "$R2_ACCESS_KEY_ID" ] || { echo "fuel: Cloudflare did not verify the token"; exit 1; }
  R2_SECRET_ACCESS_KEY=$(printf %s "$tok" | shasum -a 256 | cut -d' ' -f1)
  R2_S3_ENDPOINT=https://$ACCOUNT.r2.cloudflarestorage.com
  CLOUDFLARE_PURGE_TOKEN=${CLOUDFLARE_PURGE_TOKEN:-$tok}   # best effort: publish.mjs warns if it may not purge
  unset tok
fi
export EIA_API_KEY R2_ACCESS_KEY_ID R2_SECRET_ACCESS_KEY R2_S3_ENDPOINT CLOUDFLARE_PURGE_TOKEN

cd "$(dirname "$0")/.."   # roads/
echo "fuel: $(date -u +%FT%TZ) from $(git rev-parse --short HEAD), node $(node -v)"
rm -rf .build && npm ci --omit=dev --silent
node fuel.mjs .build
KIND=fuel node publish.mjs
want=$(node -p "require('./.build/fuel.json').weekOf")
live=$(curl -fsS "https://tiles.routeall.app/fuel/current.json?t=$(date +%s)" | node -p "JSON.parse(require('fs').readFileSync(0)).weekOf")
echo "fuel: built $want, live $live"
[ "$want" = "$live" ] || { echo "fuel: fuel/current.json still says $live"; exit 1; }
