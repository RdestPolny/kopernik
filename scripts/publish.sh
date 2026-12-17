#!/usr/bin/env bash
# Przełącza cały ruch na ostatnio wdrożoną wersję testową (scripts/deploy_test.sh).
# Cofnięcie: gcloud run services update-traffic kopernik --region europe-west1 --to-revisions <wersja>=100
set -euo pipefail
SERVICE=kopernik LIVE=https://strategiczni.ai/llms-audit
export CLOUDSDK_CORE_PROJECT="${PROJECT:-gen-lang-client-0426233159}" CLOUDSDK_RUN_REGION=europe-west1 CLOUDSDK_CORE_DISABLE_PROMPTS=1

echo "Przed:"; gcloud run services describe $SERVICE --format=json | jq -c '.status.traffic'
# Linki w mailach mają prowadzić pod główny adres, a nie testowy.
gcloud run services update $SERVICE --update-env-vars "PUBLIC_BASE_URL=$LIVE"
gcloud run services update-traffic $SERVICE --to-latest
if [ -f ~/kopernik-link.txt ]; then sed -i "s#^https://[^?]*#$LIVE/#" ~/kopernik-link.txt; fi
echo "Po:"; gcloud run services describe $SERVICE --format=json | jq -c '.status.traffic'
