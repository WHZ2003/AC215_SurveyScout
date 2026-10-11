# Environment setup (MS2 objective 1)

## On a laptop

You need Docker Desktop, `uv` and `make` (Tutorial 0). Nothing else: every service brings its
own Python from its image.

```bash
git clone https://github.com/WHZ2003/AC215_SurveyScout.git
cd AC215_SurveyScout
cp .env.example .env        # optional: add OPENAI_API_KEY, TYPESAFE_API_KEY
make run                    # builds and starts everything; the pipeline runs first
make logs                   # follow it; the first run downloads 500 papers and an 80 MB model
```

Then open http://localhost:3000 (app), http://localhost:9000/docs (API) and
http://localhost:8080/mcp (MCP endpoint). `make ps` shows which services are up.

To work on the code with the tools of L09:

```bash
make setup                  # every uv environment from its lockfile, and the pre-commit hook
make check                  # format, lint, config files, Dockerfiles, and every test suite
```

## Secrets

Keys never enter the repository (L04, L10). Model keys go in `.env`, which git and the pre-commit
hook refuse. The GCP service account key lives one folder up:

```text
parent-folder/
├── AC215_SurveyScout/
└── secrets/
    └── surveyscout-service-account.json
```

Create the service account `surveyscout-service-account` with least privilege (L10):

| Role | Needed for |
|---|---|
| Storage Object Admin, on the data bucket | DVC push and pull |
| Agent Platform User (formerly Vertex AI User) | the `vertex` embedder; Vertex AI in MS3 |

## On a GCP VM

The same `make run` works on a Compute Engine VM (L01, L02 tutorials):

1. Create an instance: e2-standard-4, Debian 12, 50 GB disk.
2. SSH in and install Docker and git:
   ```bash
   sudo apt-get update && sudo apt-get install -y git make docker.io docker-compose-v2
   sudo usermod -aG docker $USER && newgrp docker
   curl -LsSf https://astral.sh/uv/install.sh | sh
   ```
3. Clone the repository, copy the key into `../secrets/`, then `make run`.
4. The services publish on 127.0.0.1 only. To see the app from a laptop, tunnel instead of
   opening the firewall: `gcloud compute ssh <vm> -- -L 3000:localhost:3000 -L 9000:localhost:9000`.

## Screenshots for MS2

Put the screenshots of the running instances here (Docker Desktop, the VM, `make ps`):

- `docs/images/frontend_home.png`, `docs/images/frontend_run.png`: the app, from a local run
- TODO: `docs/images/vm_instance.png`, `docs/images/docker_ps.png`
