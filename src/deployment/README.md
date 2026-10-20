# deployment

Infrastructure as code for GCP (the course template's placeholder): the cluster, the storage
buckets, the service accounts and IAM. Nothing runs here yet: MS2 runs locally (`make run`, or
the same command on a VM; [docs/environment.md](../../docs/environment.md)).

Planned for MS4 and MS5 (Pulumi): the GCS bucket that is the DVC remote, Artifact Registry for
the images, a least-privilege service account per service (L10), and the GKE cluster that runs
the services, with scheduled re-collection and re-indexing.
