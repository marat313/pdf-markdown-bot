#!/usr/bin/env bash
# Run only from a private checkout or unpacked GitHub archive in Cloud Shell, in a dedicated project.
set -euo pipefail
set +x
cd "$(dirname "$0")"
MODE=${1:-plan}
REGION=us-central1
CPU=${PDFSCAN_CPU:-2}
RAM=${PDFSCAN_RAM:-4Gi}
WORKERS=${PDFSCAN_WORKERS:-$CPU}
[[ $CPU =~ ^(2|4|8)$ && $WORKERS =~ ^[1-8]$ ]] && (( WORKERS <= CPU )) || { echo "Invalid CPU/worker count"; exit 2; }
case "$CPU:$RAM" in 2:4Gi|4:8Gi|8:16Gi|8:32Gi) ;; *) echo "Unsupported CPU/RAM pair"; exit 2;; esac
if [[ $MODE == plan ]]; then
  echo "Plan only. No changes. Conversion: $CPU vCPU / $RAM, $WORKERS workers, 2h timeout. Billing required."
  exit 0
fi
[[ $MODE == check || $MODE == prepare || $MODE == activate || $MODE == rollback ]] || exit 2
: "${PROJECT_ID:?Set PROJECT_ID for a new dedicated project first}"
[[ $PROJECT_ID =~ ^[a-z][a-z0-9-]{4,28}[a-z0-9]$ ]] || exit 2
export CLOUDSDK_CORE_PROJECT="$PROJECT_ID"
PROJECT="$PROJECT_ID"
BUCKET="$PROJECT-pdfscan-files"
JOB=pdfscan-worker
WEB=pdfscan-web
SECRET=pdfscan-token
if [[ $MODE == check || $MODE == prepare ]]; then
  enabled=$(gcloud billing projects describe "$PROJECT" --quiet --format='value(billingEnabled)') || {
    echo 'Не удалось проверить статус Billing. Ресурсы не созданы.'
    exit 1
  }
  echo "$PROJECT billingEnabled=$enabled"
  [[ ${enabled,,} == true ]] || exit 1
  docker info >/dev/null
  if [[ $MODE == check ]]; then
    echo 'Проверка пройдена. Ресурсы не созданы.'
    exit 0
  fi
  digest=$(sha256sum Dockerfile *.py upload.js | sha256sum)
  IMAGE="$REGION-docker.pkg.dev/$PROJECT/pdfscan/app:${digest:0:16}"
fi
BASE="projects/$PROJECT/locations/$REGION/jobs/$JOB"
if [[ $MODE != prepare ]]; then
  if [[ $MODE == activate ]]; then
    URL=$(gcloud run services describe "$WEB" --region="$REGION" --format='value(status.url)')
    curl --fail --max-time 90 "$URL/health"
  else
    URL=https://pdf-markdown-bot.onrender.com
    curl --fail --max-time 90 "$URL/health"
  fi
  read -rp "Change Telegram webhook to $URL? Type SWITCH: " OK
  [[ $OK == SWITCH ]] || exit 1
  export URL
  gcloud secrets versions access latest --secret="$SECRET" | python3 -c '
import sys, json, os, hmac, urllib.request
token=sys.stdin.read().strip()
url=os.environ["URL"]+"/telegram"
def call(method,data):
    r=urllib.request.Request("https://api.telegram.org/bot"+token+"/"+method,json.dumps(data).encode(),{"Content-Type":"application/json"})
    response=json.load(urllib.request.urlopen(r,timeout=30))
    if not response["ok"]: raise RuntimeError()
    return response["result"]
try:
    call("setWebhook",dict(url=url,allowed_updates=["message"],max_connections=1,secret_token=hmac.digest(token.encode(),b"telegram-webhook-v1","sha256").hex(),drop_pending_updates=False))
    if call("getWebhookInfo",{})["url"] != url:raise RuntimeError()
except Exception:sys.exit("Check webhook state before retrying.")
print("Webhook verified")'
  exit 0
fi
echo "Resources may incur charges. Target project: $PROJECT"
read -rp 'Type the project ID to prepare resources without switching Telegram: ' OK
[[ $OK == "$PROJECT" ]] || exit 1
read -rp 'Telegram OWNER_ID: ' OWNER
[[ $OWNER =~ ^[0-9]+$ ]] || exit 2
gcloud services enable run.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com storage.googleapis.com iam.googleapis.com
if ! gcloud secrets describe "$SECRET" >/dev/null 2>&1; then
  read -rsp 'BotFather token: ' TOKEN; echo
  [[ $TOKEN =~ ^[0-9]+:[a-zA-Z0-9_-]+$ ]] || exit 2
  printf '%s' "$TOKEN" | gcloud secrets create "$SECRET" --replication-policy=user-managed --locations="$REGION" --data-file=-
  unset TOKEN
fi
if ! gcloud storage buckets describe "gs://$BUCKET" >/dev/null 2>&1; then
  gcloud storage buckets create "gs://$BUCKET" --location="$REGION" --uniform-bucket-level-access --public-access-prevention --soft-delete-duration=0
fi
[[ $(gcloud storage buckets describe "gs://$BUCKET" --format='value(projectNumber)' --raw) == "$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')" ]] || { echo 'Check bucket ownership'; exit 1; }
gcloud storage buckets update "gs://$BUCKET" --lifecycle-file=cloud-lifecycle.json
for NAME in "$WEB" "$JOB"; do
  SA="$NAME@$PROJECT.iam.gserviceaccount.com"
  gcloud iam service-accounts describe "$SA" >/dev/null 2>&1 || gcloud iam service-accounts create "$NAME"
  gcloud secrets add-iam-policy-binding "$SECRET" --member="serviceAccount:$SA" --role=roles/secretmanager.secretAccessor >/dev/null
  gcloud storage buckets add-iam-policy-binding "gs://$BUCKET" --member="serviceAccount:$SA" --role=roles/storage.objectUser >/dev/null
done
gcloud artifacts repositories describe pdfscan --location="$REGION" >/dev/null 2>&1 || gcloud artifacts repositories create pdfscan --location="$REGION" --repository-format=docker
gcloud auth configure-docker "$REGION-docker.pkg.dev" --quiet
docker build --platform linux/amd64 -t "$IMAGE" .
docker run --rm -e OWNER_ID=42 -e BOT_TOKEN=test "$IMAGE" python -m unittest -q
docker push "$IMAGE"
COMMON=(--region="$REGION" --image="$IMAGE" --command=python --args=-u,cloud.py --set-secrets="BOT_TOKEN=$SECRET:latest")
ENV="OWNER_ID=$OWNER,PDFSCAN_BUCKET=$BUCKET"
gcloud run jobs deploy "$JOB" "${COMMON[@]}" --service-account="$JOB@$PROJECT.iam.gserviceaccount.com" --set-env-vars="$ENV,PDFSCAN_WORKERS=$WORKERS" --cpu="$CPU" --memory="$RAM" --task-timeout=7200s --tasks=1 --parallelism=1 --max-retries=0
gcloud run jobs add-iam-policy-binding "$JOB" --region="$REGION" --member="serviceAccount:$WEB@$PROJECT.iam.gserviceaccount.com" --role=roles/run.jobsExecutorWithOverrides >/dev/null
gcloud run deploy "$WEB" "${COMMON[@]}" --service-account="$WEB@$PROJECT.iam.gserviceaccount.com" --set-env-vars="$ENV,PDFSCAN_JOB=$BASE" --cpu=1 --memory=1Gi --min-instances=0 --max-instances=1 --concurrency=4 --timeout=180 --allow-unauthenticated
URL=$(gcloud run services describe "$WEB" --region="$REGION" --format='value(status.url)')
gcloud run services update "$WEB" --region="$REGION" --update-env-vars="RENDER_EXTERNAL_URL=$URL"
curl --fail --max-time 90 "$URL/health"
echo 'Gateway ready. Telegram has not been switched.'
