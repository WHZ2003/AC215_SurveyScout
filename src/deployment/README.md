# GCP application VM

The public frontend and real RAG API now run on Cloud Run; see [Cloud Run deployment](CLOUD_RUN.md)
for the application URL, runtime settings and update instructions. This VM continues to host
the persistent paper library, PostgreSQL memory and MCP retrieval service. The IAP access
instructions below also provide access to the retained VM application fallback.

The application and existing data were migrated to `surveyscout-app` in project
`jovial-root-508703-n0`, zone `us-central1-a`, on 2026-11-12. The public relevance API remains
on Cloud Run; the main app preserves the original `auto` provider selection (currently DeepSeek),
rather than replacing it with the untrained baseline.

## Access

The VM's frontend/API ports are bound to loopback. SSH is restricted to Google IAP
(`35.235.240.0/20`); MCP and PostgreSQL also bind to the private VM address for Cloud Run,
with ingress restricted to `10.42.0.0/24`. There is no public HTTP or database firewall rule.
Run from the repository root and keep the command running:

```powershell
$env:CLOUDSDK_CONFIG="$PWD/.local/gcloud-config" # this machine's existing login
./src/deployment/connect.ps1 -Gcloud "$PWD/.local/gcloud-sdk/google-cloud-sdk/bin/gcloud.cmd"
```

Then open http://localhost:3000 and http://localhost:9000/docs. These localhost addresses reach
the cloud VM through SSH, not local application containers. Stop the command to close the tunnel.
Another team member should use their own Google identity and SSH key, never copy this machine's
private key. They need IAP tunnel access and an authorized VM login; adding team access is a
separate IAM operation. The scripts pin this VM's host fingerprint and use the Linux username
`surveyscout` because the local numeric Windows username cannot be created by Debian's guest agent.

## Runtime and storage

- Debian 12, `e2-standard-4` (4 vCPU, 16 GiB); 30 GB boot disk.
- Separate 100 GB balanced persistent disk `surveyscout-data`, mounted at `/srv/surveyscout`.
  It is not automatically deleted with the VM. Docker data and volumes live on this disk.
- Code and paper files: `/srv/surveyscout/app`; backups: `/srv/surveyscout/backups`.
- Compose: root `docker-compose.yml` plus `src/deployment/compose.vm.yml`.
- Serving containers restart automatically; `surveyscout.service` starts the stack at boot.
- Collector and processor are tools-profile jobs, not automatically rerun during application
  startup. Existing cards, graph and vectors are preserved; a refresh is a deliberate operation.

On the VM:

```bash
cd /srv/surveyscout/app
sudo docker compose -f docker-compose.yml -f src/deployment/compose.vm.yml ps
sudo docker compose -f docker-compose.yml -f src/deployment/compose.vm.yml logs --tail=50
sudo systemctl restart surveyscout.service
```

`start-app.sh` fetches the approved runtime configuration from Secret Manager into a root-only
`.env` (mode 600). It contains the approved DeepSeek key, selected nonsecret settings, and a new
random database password. No model key or service-account JSON is built into an image.

## Migration and recovery

The source migration includes 517 data files, 500 papers, 1138 vector chunks, 3 existing review
runs, 595 memories and 204 report artifacts. All data-file hashes and all 15 PostgreSQL table
row counts matched before the new deployment smoke test. Chroma and model-cache volumes were
archived while stopped. Local originals were retained.

The private bucket `gs://jovial-root-508703-n0-surveyscout-data` stores the migration files under
`migration/20261112/`. `package_source.py` includes current Git-visible files and data, never
`.env`, `.local`, or service-account key files. `restore-vm.sh` is a **one-time new-VM restore**:
it refuses a nonempty database or volume. Do not run it over an existing deployment.

Daily backups:

- `surveyscout-backup.timer`: 08:00 UTC plus up to 5 minutes jitter. Logical PostgreSQL dump
  and paper-data archive go to `backups/<UTC timestamp>/` in the private bucket.
- `surveyscout-daily`: daily data-disk snapshot schedule, 7-day retention. Snapshots are
  crash-consistent; the separate logical PostgreSQL backup supports database recovery.
- One manual logical backup was run successfully during migration. Full disaster recovery
  into a second VM has not been exercised. Backup artifacts currently have no automatic GCS
  expiry; monitor storage usage.

The repository's original DVC remote is unchanged and points at a different bucket. The new
bucket currently holds migration and backup artifacts, not a verified DVC push history.

## Permissions and monitoring

VM identity: `surveyscout-vm@jovial-root-508703-n0.iam.gserviceaccount.com`.
It has `roles/storage.objectAdmin` on the application bucket,
`roles/secretmanager.secretAccessor` on `surveyscout-vm-runtime` only, and project-level
`roles/logging.logWriter` / `roles/monitoring.metricWriter`. The cloud-platform OAuth scope
does not by itself grant additional IAM access.

Google Ops Agent collects host metrics and Docker logs using `ops-agent.yaml`.
In Logs Explorer select project `jovial-root-508703-n0` and filter:

```text
resource.type="gce_instance"
resource.labels.instance_id="1125440146504216499"
log_id("surveyscout_docker")
```

VM, disk, snapshot, storage and external model use can incur charges. The VM is single-instance,
not highly available. No budget alert or custom on-call notification was configured. Stopping
the VM stops compute runtime, but disks, snapshots and stored backups still incur charges.
Vertex training and Vertex Pipelines remain separate MS3 work.
