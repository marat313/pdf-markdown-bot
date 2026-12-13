#!/usr/bin/env bash
# Update only the existing Cloud Run conversion job. No webhook or secret changes.
set -euo pipefail
cd "$(dirname "$0")/.."
: "${PROJECT_ID:?Set PROJECT_ID to the existing dedicated PdfScan project}"
[[ "$PROJECT_ID" =~ ^[a-z][a-z0-9-]{4,28}[a-z0-9]$ ]] || exit 2
P="$PROJECT_ID"
REGION=us-central1
CPU=${PDFSCAN_CPU:-2}
RAM=${PDFSCAN_RAM:-4Gi}
WORKERS=${PDFSCAN_WORKERS:-$CPU}
[[ "$WORKERS" =~ ^[1-8]$ ]] || exit 2
case "$CPU:$RAM" in 2:4Gi|4:8Gi|8:16Gi|8:32Gi) ;; *) echo "Unsupported CPU/RAM"; exit 2;; esac
(( WORKERS <= CPU )) || exit 2
gcloud run jobs describe pdfscan-worker --project="$P" --region="$REGION" --format='value(metadata.name)'
echo "Update existing job in $P to $CPU vCPU / $RAM / $WORKERS processes. Build, storage and compute can incur costs."
read -rp 'Stop sending books and wait for active jobs to finish. Type the project ID to proceed: ' OK
[[ "$OK" == "$P" ]] || exit 1
OLD=$(gcloud run jobs describe pdfscan-worker --project="$P" --region="$REGION" --format='value(spec.template.spec.template.spec.containers[0].image)')
echo "Previous image: $OLD"
gcloud run jobs executions list --job=pdfscan-worker --project="$P" --region="$REGION" --limit=5
digest=$(sha256sum Dockerfile *.py upload.js | sha256sum)
BASE_IMAGE="${OLD%%@*}"
BASE_IMAGE="${BASE_IMAGE%:*}"
[[ "$BASE_IMAGE" == "$REGION-docker.pkg.dev/$P/"* ]] || { echo "Unexpected existing image registry"; exit 1; }
IMAGE="$BASE_IMAGE:perf-${digest:0:16}"
docker build --platform linux/amd64 -t "$IMAGE" .
docker run --rm -e OWNER_ID=42 -e BOT_TOKEN=test "$IMAGE" python -m unittest -v
gcloud auth configure-docker "$REGION-docker.pkg.dev" --quiet
docker push "$IMAGE"
gcloud run jobs update pdfscan-worker --project="$P" --region="$REGION" --image="$IMAGE" --cpu="$CPU" --memory="$RAM" --update-env-vars="PDFSCAN_WORKERS=$WORKERS"
echo "Worker updated. Gateway and Telegram webhook were not changed. Send the same test PDF and compare elapsed times."
