#!/usr/bin/env bash
# Run once as the project owner. Grants deploy rights to a dedicated GitHub workflow.
set -euo pipefail
P=optical-metric-517623-u5
N=193340646286
R=us-central1
SA="pdfscan-deploy@$P.iam.gserviceaccount.com"
WORKER="pdfscan-worker@$P.iam.gserviceaccount.com"
POOL=pdfscan-github-deploy
ROLE=pdfscanJobUpdater
[[ "$(gcloud projects describe "$P" --format='value(projectNumber)')" == "$N" ]]
gcloud run jobs describe pdfscan-worker --project="$P" --region="$R" --format='value(metadata.name)'
gcloud artifacts repositories describe cloud-run-source-deploy --project="$P" --location="$R" --format='value(name)'
gcloud iam service-accounts describe "$SA" --project="$P" >/dev/null 2>&1 || gcloud iam service-accounts create pdfscan-deploy --project="$P"
gcloud iam workload-identity-pools describe "$POOL" --location=global --project="$P" >/dev/null 2>&1 || gcloud iam workload-identity-pools create "$POOL" --location=global --project="$P"
COND="assertion.repository_id=='1493825635' && assertion.ref=='refs/heads/performance-audit' && assertion.workflow_ref=='marat313/pdf-markdown-bot/.github/workflows/deploy-worker.yml@refs/heads/performance-audit'"
if gcloud iam workload-identity-pools providers describe github --workload-identity-pool="$POOL" --location=global --project="$P" >/dev/null 2>&1; then
  gcloud iam workload-identity-pools providers update-oidc github --workload-identity-pool="$POOL" --location=global --project="$P" --attribute-condition="$COND"
else
  gcloud iam workload-identity-pools providers create-oidc github --workload-identity-pool="$POOL" --location=global --project="$P" --issuer-uri=https://token.actions.githubusercontent.com --attribute-mapping='google.subject=assertion.sub,attribute.repository_id=assertion.repository_id' --attribute-condition="$COND"
fi
gcloud iam service-accounts add-iam-policy-binding "$SA" --project="$P" --role=roles/iam.workloadIdentityUser --member="principalSet://iam.googleapis.com/projects/$N/locations/global/workloadIdentityPools/$POOL/attribute.repository_id/1493825635" >/dev/null
if gcloud iam roles describe "$ROLE" --project="$P" >/dev/null 2>&1; then
  gcloud iam roles update "$ROLE" --project="$P" --permissions=run.jobs.get,run.jobs.update,run.executions.list --stage=GA
else
  gcloud iam roles create "$ROLE" --project="$P" --title='PdfScan job updater' --permissions=run.jobs.get,run.jobs.update,run.executions.list --stage=GA
fi
gcloud run jobs add-iam-policy-binding pdfscan-worker --project="$P" --region="$R" --member="serviceAccount:$SA" --role="projects/$P/roles/$ROLE" >/dev/null
gcloud projects add-iam-policy-binding "$P" --member="serviceAccount:$SA" --role=roles/run.viewer --condition=None >/dev/null
gcloud iam service-accounts add-iam-policy-binding "$WORKER" --project="$P" --member="serviceAccount:$SA" --role=roles/iam.serviceAccountUser >/dev/null
gcloud artifacts repositories add-iam-policy-binding cloud-run-source-deploy --project="$P" --location="$R" --member="serviceAccount:$SA" --role=roles/artifactregistry.writer >/dev/null
echo 'DEPLOY ACCESS READY'
