# SurveyScout on Kubernetes (GKE)

The application also runs on a GKE Autopilot cluster, `surveyscout-gke` in
`jovial-root-508703-n0`, `us-central1`. The public URL still points to
[Cloud Run](../CLOUD_RUN.md): the cluster's Services are internal (`ClusterIP`), so moving public
traffic to GKE is a separate, deliberate step (see [Exposing the cluster](#exposing-the-cluster)).

```mermaid
flowchart LR
    U[kubectl port-forward<br/>or a future Ingress] --> F[surveyscout-frontend<br/>Deployment, Next.js :3000]
    F -- /api/... --> A[surveyscout-api<br/>Deployment, FastAPI :9000]
    A -- MCP :8080 --> V[(surveyscout-app VM<br/>10.42.0.2)]
    A -- PostgreSQL :5432 --> V
    A -- HTTPS --> D[DeepSeek API]
    S[Secret Manager] -. CSI add-on .-> A
```

| Resource | What it is |
|---|---|
| `surveyscout-frontend` | Deployment and `ClusterIP` Service (port 80). Its image is built with `API_INTERNAL_URL=http://surveyscout-api:9000`, so Next.js forwards `/api/...` to the API Service |
| `surveyscout-api` | Deployment and `ClusterIP` Service (port 9000), 1 vCPU and 1 GiB, as on Cloud Run |
| `surveyscout-api` ServiceAccount | Workload Identity principal with `secretmanager.secretAccessor` on the two application secrets only |
| `surveyscout-api-secrets` | `SecretProviderClass` of the GKE Secret Manager add-on: mounts the DeepSeek key and the database URL as files; no secret value is stored in the cluster or the repository |
| `surveyscout-gke-data` firewall rule | lets the pod range `10.182.0.0/17` reach only TCP 5432 and 8080 on the data VM (tag `surveyscout-app`) |

The cluster and Cloud Run share the data VM: the same library, review history and project memory.
A review started on either deployment is visible on both.

Verified on 2026-12-11 through `kubectl port-forward`, with the images of commit `72f6568` built
for the cluster (frontend `sha256:fed028b5…`, api `sha256:29303ae3…`): the home page, status,
search, review history and a project knowledge page; a full review of "How is long-context
retrieval in large language models evaluated?" (5 papers, 4 sections, no citation removed) with
no container restart; and a review interrupted by the probe problem described under
[Health checks](#health-checks), resumed to completion.

## Prerequisites

- `gcloud` with the `kubectl` and `gke-gcloud-auth-plugin` components
  (`gcloud components install kubectl gke-gcloud-auth-plugin`).
- An account that can administer GKE, Compute firewall rules, Secret Manager IAM and Cloud Build in
  the project.
- The data VM and the two secrets of the [Cloud Run deployment](../CLOUD_RUN.md).

## Create the cluster (once)

```bash
gcloud services enable container.googleapis.com --project=jovial-root-508703-n0
gcloud container clusters create-auto surveyscout-gke --project=jovial-root-508703-n0 \
  --region=us-central1 --network=surveyscout-network --subnetwork=surveyscout-us-central1 \
  --enable-secret-manager

# The pod range GKE added to the subnet (10.182.0.0/17 for this cluster).
gcloud container clusters describe surveyscout-gke --region=us-central1 \
  --project=jovial-root-508703-n0 --format="value(clusterIpv4Cidr)"
gcloud compute firewall-rules create surveyscout-gke-data --project=jovial-root-508703-n0 \
  --network=surveyscout-network --direction=INGRESS --source-ranges=10.182.0.0/17 \
  --target-tags=surveyscout-app --allow=tcp:5432,tcp:8080

PRINCIPAL=principal://iam.googleapis.com/projects/152050839370/locations/global/workloadIdentityPools/jovial-root-508703-n0.svc.id.goog/subject/ns/surveyscout/sa/surveyscout-api
for secret in surveyscout-cloudrun-deepseek surveyscout-cloudrun-database; do
  gcloud secrets add-iam-policy-binding "$secret" --project=jovial-root-508703-n0 \
    --role=roles/secretmanager.secretAccessor --member="$PRINCIPAL"
done
```

## Continuous deployment

Every push to `main` deploys to this cluster once all CI jobs have passed: the `deploy` job of
[ci.yml](../../../.github/workflows/ci.yml) builds both images on the runner, pushes them to
Artifact Registry tagged `gke-<commit>`, pins their digests with `set-images.py`, runs
`kubectl apply -k`, waits for both rollouts and checks `/api/v1/status` through the frontend
inside the cluster. The run's summary lists the deployed digests and Pods. Pull requests and other
branches run the tests only.

The job signs in with Workload Identity Federation, without a stored key:

| Piece | Setting |
|---|---|
| Pool and provider | `github` / `surveyscout-main`, issuer `https://token.actions.githubusercontent.com` |
| Provider condition | `assertion.repository == 'WHZ2003/AC215_SurveyScout' && assertion.ref == 'refs/heads/main'`: only this repository's `main` branch gets a token |
| Service account | `surveyscout-github-deploy`, with `roles/container.developer` on the project and `roles/artifactregistry.writer` on the `surveyscout` repository only |
| Impersonation | `roles/iam.workloadIdentityUser` for `principalSet://…/workloadIdentityPools/github/attribute.repository/WHZ2003/AC215_SurveyScout` |

Created with:

```bash
P=jovial-root-508703-n0
SA=surveyscout-github-deploy@$P.iam.gserviceaccount.com
gcloud services enable sts.googleapis.com iamcredentials.googleapis.com --project=$P
gcloud iam service-accounts create surveyscout-github-deploy --project=$P
gcloud projects add-iam-policy-binding $P --member="serviceAccount:$SA" \
  --role=roles/container.developer --condition=None
gcloud artifacts repositories add-iam-policy-binding surveyscout --project=$P --location=us-central1 \
  --member="serviceAccount:$SA" --role=roles/artifactregistry.writer
gcloud iam workload-identity-pools create github --project=$P --location=global
gcloud iam workload-identity-pools providers create-oidc surveyscout-main --project=$P \
  --location=global --workload-identity-pool=github \
  --issuer-uri="https://token.actions.githubusercontent.com" \
  --attribute-mapping="google.subject=assertion.sub,attribute.repository=assertion.repository,attribute.ref=assertion.ref" \
  --attribute-condition="assertion.repository == 'WHZ2003/AC215_SurveyScout' && assertion.ref == 'refs/heads/main'"
gcloud iam service-accounts add-iam-policy-binding $SA --project=$P --role=roles/iam.workloadIdentityUser \
  --member="principalSet://iam.googleapis.com/projects/152050839370/locations/global/workloadIdentityPools/github/attribute.repository/WHZ2003/AC215_SurveyScout"
```

The deployed digests live in the cluster, not in the repository: `kustomization.yaml` keeps the
digests of the last manual deploy, and CI overwrites them in its own checkout before applying.

## Build and deploy by hand

Build both images from a clean checkout, with the frontend pointed at the API Service:

```bash
stage=$(mktemp -d)
git archive HEAD src/frontend-app src/api-service src/deployment | tar -x -C "$stage"
cd "$stage"
gcloud builds submit . --project=jovial-root-508703-n0 --config=src/deployment/cloudbuild.app.yaml \
  --substitutions=_TAG=k8s-YOUR_TAG,_API_INTERNAL_URL=http://surveyscout-api:9000
```

Set the two digests the build printed, then apply:

```bash
gcloud container clusters get-credentials surveyscout-gke --region=us-central1 \
  --project=jovial-root-508703-n0
REGISTRY=us-central1-docker.pkg.dev/jovial-root-508703-n0/surveyscout
python3 src/deployment/k8s/set-images.py \
  --api "$REGISTRY/api@sha256:API_DIGEST" --frontend "$REGISTRY/frontend@sha256:FRONTEND_DIGEST"
kubectl apply -k src/deployment/k8s
kubectl -n surveyscout rollout status deployment/surveyscout-api
kubectl -n surveyscout rollout status deployment/surveyscout-frontend
```

`set-images.py` refuses anything but these two repositories pinned by SHA-256. On a new cluster
the `SecretProviderClass` kind appears a few seconds after the Secret Manager add-on starts; if
the first `apply` reports that the kind is missing, run it again.

## Use and check it privately

```bash
kubectl -n surveyscout port-forward svc/surveyscout-frontend 8088:80
# then open http://localhost:8088, or:
curl http://localhost:8088/api/v1/status
```

`port-forward` attaches to one Pod; when that Pod is removed (for example by scaling down), start
it again.

## Scaling

Replicas are scaled by hand with `kubectl scale`; Autopilot adds or removes nodes to fit them.

```bash
kubectl -n surveyscout scale deployment/surveyscout-frontend --replicas=3
kubectl -n surveyscout rollout status deployment/surveyscout-frontend
kubectl -n surveyscout get pods -l app=surveyscout-frontend -o wide
kubectl -n surveyscout get endpointslices -l kubernetes.io/service-name=surveyscout-frontend
kubectl -n surveyscout scale deployment/surveyscout-frontend --replicas=1
```

Recorded runs, with every command and its unedited output:

- [frontend 1 → 3 → 1](../../../docs/evidence/k8s/scaling-frontend-20261211.txt): three Pods on
  two nodes (Autopilot added one), three endpoints behind the Service, back to one Pod.
- [API 1 → 2 → 1](../../../docs/evidence/k8s/scaling-api-20261211.txt), with no review running:
  a second Pod ready in 18 seconds, two endpoints behind the Service, six status requests answered
  through it, back to one Pod.

The frontend is stateless and scales freely. A review runs inside the API process that started it
and saves its state to PostgreSQL after each step, so any API replica can show any review, but
scaling the API down stops the reviews running in the removed Pods; Resume continues them from
their saved steps. Scale the API down only when no review is running.

## Health checks

The API's startup and readiness probes call `/api/v1/status`, which reaches the library through
MCP; the liveness probe calls `/health`. Screening keeps the API busy for seconds at a time. With
the default one-second probe timeout, the first review on the cluster was restarted mid-run by the
liveness probe; the probes now allow ten seconds and the liveness probe restarts the container
only after three minutes without an answer.

## Exposing the cluster

Not done yet: the public URL stays on Cloud Run. To serve the app from GKE, change the frontend
Service to `type: LoadBalancer` (or add an Ingress) and point users to its address. The app has
no login, so a public address lets anyone start paid model requests, as on Cloud Run.

## Cost and cleanup

Autopilot bills the Pods' requests (1.25 vCPU and 1.5 GiB at one replica each) plus the cluster
fee, which the GKE free tier covers for one cluster per billing account. To remove everything:

```bash
gcloud container clusters delete surveyscout-gke --region=us-central1 --project=jovial-root-508703-n0
gcloud compute firewall-rules delete surveyscout-gke-data --project=jovial-root-508703-n0
for secret in surveyscout-cloudrun-deepseek surveyscout-cloudrun-database; do
  gcloud secrets remove-iam-policy-binding "$secret" --project=jovial-root-508703-n0 \
    --role=roles/secretmanager.secretAccessor --member="$PRINCIPAL"
done
```
