# Environment setup (MS2 objective 1)

## On a laptop

You need Docker Desktop and `make` (Tutorial 0) to run everything; `uv` only to work on the code
outside containers. Every service brings its own Python or Node from its image.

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

## Running instances for MS2

- [a screenshot of the running containers](images/running_instances.png) (`make ps`, rendered
  from the terminal), and the same [output as text](evidence/compose_ps.txt): the pipeline
  containers exited with code 0 after their work, and every serving container is healthy
- [the pipeline's log](evidence/pipeline_run.log) of a run from a fresh clone
- the app, from a local run: [home](images/frontend_home.png), [a finished review](images/frontend_run.png)
- the MS1 [wireframe](images/wireframe_ms1.png) the app follows
- TODO before submission: a screenshot of the containers in Docker Desktop
  (`docs/images/docker_desktop.png`), and of the VM if one is used (`docs/images/vm_instance.png`)

For development, each service has `docker-shell.sh`: it builds the service's `dev` image and
opens it with the code mounted, so edits are live while the environment stays in `/opt/venv`.
