#!/usr/bin/env bash
# One-time, read-only Cloud Run diagnostics identity. Run in Cloud Shell.
set -euo pipefail
: "${PROJECT_ID:?Set PROJECT_ID to the existing dedicated PdfScan project}"
[[ "$PROJECT_ID" =~ ^[a-z][a-z0-9-]{4,28}[a-z0-9]$ ]] || exit 2
P="$PROJECT_ID"
N=$(gcloud projects describe "$P" --format='value(projectNumber)')
[[ "$N" =~ ^[0-9]+$ ]] || exit 2
echo "Project: $P ($N). Creates a read-only federated identity, not compute resources."
read -rp 'Type the project ID to authorize: ' OK
[[ "$OK" == "$P" ]] || exit 1
gcloud services enable iam.googleapis.com iamcredentials.googleapis.com sts.googleapis.com --project="$P"
SA="pdfscan-diagnostics@$P.iam.gserviceaccount.com"
POOL=pdfscan-github-diag
PROVIDER=github
gcloud iam service-accounts describe "$SA" --project="$P" >/dev/null 2>&1 || gcloud iam service-accounts create pdfscan-diagnostics --project="$P"
gcloud iam workload-identity-pools describe "$POOL" --location=global --project="$P" >/dev/null 2>&1 || gcloud iam workload-identity-pools create "$POOL" --location=global --project="$P"
# Restrict immutable repository ID, exact branch and workflow.
COND="assertion.repository_id=='1493825635' && assertion.ref=='refs/heads/performance-audit' && assertion.workflow_ref=='marat313/pdf-markdown-bot/.github/workflows/cloud-diagnostics.yml@refs/heads/performance-audit'"
gcloud iam workload-identity-pools providers create-oidc "$PROVIDER" --workload-identity-pool="$POOL" --location=global --project="$P" --issuer-uri=https://token.actions.githubusercontent.com --attribute-mapping='google.subject=assertion.sub,attribute.repository_id=assertion.repository_id' --attribute-condition="$COND"
gcloud iam service-accounts add-iam-policy-binding "$SA" --project="$P" --role=roles/iam.workloadIdentityUser --member="principalSet://iam.googleapis.com/projects/$N/locations/global/workloadIdentityPools/$POOL/attribute.repository_id/1493825635"
for ROLE in roles/run.viewer roles/logging.viewer; do
  gcloud projects add-iam-policy-binding "$P" --member="serviceAccount:$SA" --role="$ROLE" --condition=None >/dev/null
done
printf 'GitHub Actions repository variables (not secrets):\nPDFSCAN_PROJECT=%s\nPDFSCAN_DIAGNOSTICS_SA=%s\nPDFSCAN_WIF_PROVIDER=projects/%s/locations/global/workloadIdentityPools/%s/providers/%s\n' "$P" "$SA" "$N" "$POOL" "$PROVIDER"
