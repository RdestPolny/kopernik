#!/usr/bin/env bash
# Wystawia bieżący kod jako wersję testową Cloud Run pod osobnym adresem. Ruch na produkcji zostaje bez zmian.
# Link zespołu z tokenem zapisuje w ~/kopernik-link.txt, żeby nie trafił na ekran ani do logów.
set -euo pipefail
cd "$(dirname "$0")/.."
SERVICE=kopernik REGION=europe-west1 TAG=test
export CLOUDSDK_CORE_PROJECT="${PROJECT:-gen-lang-client-0426233159}" CLOUDSDK_RUN_REGION=$REGION CLOUDSDK_CORE_DISABLE_PROMPTS=1

config=$(gcloud run services describe $SERVICE --format=json)
echo "Zmienne w usłudze (bez wartości):"
jq -r '.spec.template.spec.containers[0].env[]? | .name + (if .valueFrom then "[sekret]" elif (.value // "") == "" then "[puste]" elif (.name | test("MODEL")) then "=" + .value else "" end)' <<<"$config" | paste -sd' ' -
echo "Ruch:"; jq -c '.status.traffic' <<<"$config"

value() { jq -r --arg n "$1" '.spec.template.spec.containers[0].env[]? | select(.name == $n) | .value // empty' <<<"$config"; }
pro=$(value PRO_TOKEN); pro=${pro:-$(openssl rand -hex 16)}
unlock=$(value UNLOCK_SECRET); unlock=${unlock:-$(openssl rand -hex 32)}
base="https://$TAG---$(jq -r '.status.url' <<<"$config" | sed 's#https://##')/llms-audit"

gcloud run deploy $SERVICE --source . --no-traffic --tag $TAG --no-cpu-throttling \
  --update-env-vars "PRO_TOKEN=$pro,UNLOCK_SECRET=$unlock,PUBLIC_BASE_URL=$base"

(umask 077; echo "$base/?pro=$pro" > ~/kopernik-link.txt)
echo "GOTOWE: $base/"
gcloud run services describe $SERVICE --format=json | jq -c '.status.traffic'
