# SurveyScout on Cloud Run

Application: https://surveyscout-6diii3o43q-uc.a.run.app

Verified revision: `surveyscout-00004-8br`, deployed on 2026-12-11 from the source of commit
`014a0ac` (Cloud Build tag `m4-5ded686-20261211`, named after a local commit with the same tree):

- frontend `sha256:27db810e2d3db325b610a76e32e113d792dae84efbb23ebab0a09d1ab473ccb7`
- api `sha256:48c843805555014fd4238790d40fc7e68d407bda67a9b067b631a2d0da1adf8c`

This revision carries the Milestone 4 frontend and screening fixes. Checked after rollout:
`/api/v1/status`, search, the existing review history, the project knowledge page of
`run:2a25f0c08758` (114 of 114 claims shown), the not-found page of a missing review, and a
new review at the default input budget that split its screening windows into whole papers and
finished. The previous revision, `surveyscout-00003-75d` (images built on 2026-11-12), remains
available for rollback. The [public homepage screenshot](../../docs/images/cloudrun_app_20261112.jpg)
shows the first revision, `surveyscout-00001-ct7`, on 2026-11-12.

The `surveyscout` service in `jovial-root-508703-n0`, `us-central1`, runs the Next.js
frontend and the real RAG API as two containers. The browser uses `/api/v1/...` on the
same HTTPS origin; Next.js forwards these requests to the API at `127.0.0.1:9000`.
The API uses `deepseek-flash` for both generation and relevance screening. The separate
`surveyscout-relevance` baseline service is not on this request path.

## Persistent data

Direct VPC egress connects the API to the existing `surveyscout-app` VM at `10.42.0.2`:

- MCP on port 8080 serves the existing paper files, Chroma index and graph.
- PostgreSQL on port 5432 stores the same review history and project memory.
- The `surveyscout-cloudrun-data` firewall rule permits these ports only from
  `10.42.0.0/24` to the VM's `surveyscout-app` network tag. Neither data port is
  exposed on the VM's external address. Other existing services remain loopback-bound.
- The VM's original persistent disk, Docker volumes, backups and startup service remain.
  `/srv/surveyscout/cloudrun-data.env` enables the private-port Compose override at boot.

At deployment the library contained 1,000 papers and 2,287 vector chunks, with versions
`library-20261111-63b7d3a5`, `index-20261111-29f430b3` and `graph-20261111-e0319199`.
The existing 5 runs, 358 artifacts, 1,049 memories and 127 sources were retained.
A database backup is at `/srv/surveyscout/backups/pre-cloudrun-20261112/postgres.dump`.
Deployment smoke reviews add new records; they do not replace the historical records.

## Runtime and access

The service is public for the teaching staff to use without a Google login. This is a
shared application: anyone who obtains the URL can see reports and memory, start paid
model requests, and edit project memory. There is no per-user isolation or login.
Publication of this scope was explicitly approved. Secret values are not sent to the
browser or included in either image.

The dedicated `surveyscout-app-run` service account can read only the application's
two Secret Manager secrets: `surveyscout-cloudrun-deepseek` and
`surveyscout-cloudrun-database`. The manifest pins version 1. Secrets use user-managed
replication in `us-central1` to comply with this project's location policy.

Reviews continue after the start endpoint returns HTTP 202. Consequently this deployment
uses instance-based billing (CPU always allocated), minimum 1 and maximum 1 instance,
with a total of 2 vCPUs and 1.5 GiB memory. Idle capacity is billed. This is not a
scale-to-zero deployment. During maintenance or redeployment, unfinished work can be
interrupted; checkpoints and memory remain in PostgreSQL, and the existing Resume flow
can continue an interrupted review. Minimum instances do not guarantee uninterrupted jobs.
The data VM remains a single point of availability and must stay running.

## Build and update

Run these commands in an authenticated Cloud Shell from a clean source checkout.
Stage only tracked application source; never upload `.env`, local databases or keys:

```bash
stage=$(mktemp -d)
git archive HEAD src/frontend-app src/api-service src/deployment | tar -x -C "$stage"
cd "$stage"
gcloud builds submit . --project=jovial-root-508703-n0 \
  --config=src/deployment/cloudbuild.app.yaml --substitutions=_TAG=YOUR_UNIQUE_TAG
```

Read the two image digests from the successful build result, then render and deploy:

```bash
python3 src/deployment/render-cloudrun.py \
  --frontend us-central1-docker.pkg.dev/jovial-root-508703-n0/surveyscout/frontend@sha256:FRONTEND_DIGEST \
  --api us-central1-docker.pkg.dev/jovial-root-508703-n0/surveyscout/api@sha256:API_DIGEST \
  --output /tmp/surveyscout-service.yaml
gcloud run services replace /tmp/surveyscout-service.yaml \
  --project=jovial-root-508703-n0 --region=us-central1
```

Check that there are no active reviews before deploying. Verify `/api/v1/status`, search,
existing reviews and memory after rollout. The API startup probe tests the real library
connection, and the frontend waits for it before starting. The database socket wait handles
Direct VPC startup delays. Updating the service preserves its existing IAM policy.

## Rollback

For a later application regression, move traffic back to a previously verified revision:

```bash
gcloud run services update-traffic surveyscout --region=us-central1 \
  --project=jovial-root-508703-n0 --to-revisions=KNOWN_GOOD_REVISION=100
```

This changes application traffic only; do not restore an old database over newer memory.
The loopback VM frontend/API remain available through the existing IAP SSH tunnel as a
fallback. The private-port override must remain enabled while Cloud Run uses the data VM.
To withdraw anonymous access, remove `allUsers` from this service's `roles/run.invoker` IAM
binding. This does not delete data or stop the minimum running instance.
