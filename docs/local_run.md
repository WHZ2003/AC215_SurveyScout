# Containerized local SurveyScout (DeepSeek + persistent memory)

The integrated stack now runs an additive `graph-index` job before MCP starts. It reuses the
existing chunks and writes only graph tables/caches; paper and memory data are preserved.
See [graph integration](graph_integration.md) for four retrieval modes and bounded real-API
verification. A completed `graph-index` container with exit code 0 is expected.

All application computation runs in Linux containers: collection, preprocessing, MiniLM/ONNX
embedding, Chroma retrieval, MCP, API/memory/context assembly and the production Next.js app.
There is no native Python/Node fallback. The previous native verification remains historical
evidence; it does not establish that the new containers have been built or run.

## Prerequisites and dependency policy

Install/start Docker Desktop with Linux containers and Compose v2. The host needs no Python
virtual environment or Node install to run the app. Every Python image uses pinned uv 0.13.0,
`pyproject.toml`, `uv.lock`, and `uv sync --locked`, installing to `/opt/venv` outside mounts.
Calling `python` inside these images uses that uv-created environment through PATH.
Each Python Dockerfile has three stages from that one lock (L04, L09): `build` (uv installs
`/opt/venv`), `dev` (adds the tests; the `api-tests` service and `docker-shell.sh` use it) and
`run` (only `/opt/venv` and the code, no uv; what Compose runs). The verification services run
the API's `run` image with `scripts/` mounted read-only at `/checks`. Next.js
uses `npm ci` and package-lock.json inside its image; uv manages Python, not JavaScript packages.
Developer-only static/unit checks may use `uv run --locked`; do not recreate the old mixed
`.local/venv` runtime or install application dependencies with pip/conda/python -m venv.

The configured MiniLM embedder is ONNX CPU inference. There is no local CUDA training or GPU
inference path to expose. DeepSeek inference is a remote API; API client/context processing
runs inside the API container. GPU enablement would require a future GPU-capable workload
and image, not just adding a Compose GPU reservation.

## Start the existing local corpus without rebuilding it

Keep the private root `.env` (never print it). Relevant variables:

```dotenv
DEEPSEEK_API_KEY=your-key
DEEPSEEK_MODEL=deepseek-flash
LLM_PROVIDER=deepseek
RELEVANCE_PROVIDER=llm
EMBEDDER=minilm
CARD_PROVIDER=heuristic
```

From the project root in PowerShell:

```powershell
./scripts/start-local.ps1
```

The launcher first checks Docker/Compose, then stops only the recorded legacy native project
processes and starts the containers. If Docker is missing, it fails explicitly. To stop the
old native processes independently, use `./scripts/stop-native.ps1`.

Equivalent commands after stopping any legacy native listeners:

```powershell
docker compose -f docker-compose.local.yml up --build --detach --wait
docker compose -f docker-compose.local.yml ps
docker compose -f docker-compose.local.yml logs --tail 100
```

App: http://localhost:3000 ; API: http://localhost:9000/docs ; MCP: http://localhost:8080/mcp.
The paid verification services have profiles and do NOT run during normal startup.

`./data` is mounted at `/data`: existing `library.sqlite` task/memory tables, paper Markdown,
`processed/index.json`, and `chromadb-local` remain in place. Embedded Chroma needs a writable
mount. Never run native and container MCP processes against the same embedded files, or run
preprocessing while MCP is serving. Model downloads are cached in a Docker named volume.
Linux hosts must make the mounted directories writable by image UID 1000.

Stop safely (does not delete volumes or corpus):

```powershell
./scripts/start-local.ps1 -Stop
# or:
docker compose -f docker-compose.local.yml down
```

Do not use `down -v` or delete the data directory. All run/memory APIs and checkpoint recovery
remain as described in [memory.md](memory.md). Forced shutdown may require 90 seconds for an
abandoned lease to expire. API restarts retain state through the mounted SQLite file.

## Optional corpus rebuild (all computation in containers)

These commands deliberately rebuild the 15-paper demonstration corpus; they are not run by
normal startup. Stop the local stack first. No Google Cloud account is needed for MiniLM.

```powershell
docker compose -f docker-compose.local.yml down
docker compose -f docker-compose.local.yml run --rm --build --entrypoint python data-collector /checks/collect_demo.py
docker compose -f docker-compose.local.yml run --rm --build data-collector references --limit 15
docker compose -f docker-compose.local.yml run --rm --build data-processor all
./scripts/start-local.ps1
```

The demo collects real arXiv abstract metadata (categories unavailable); `verify-retrieval`
expects that fixed 15-paper corpus. This is a smoke test, not a representative evaluation.
For the full collection pipeline with PostgreSQL and a Chroma server, use the original
`docker compose up --build --detach` / `make run` instead. The two stacks share host ports and
paper paths, so run only one at a time. Their database stores differ; switching to PostgreSQL
does not automatically migrate SQLite research history. The local stack preserves that history.

## Verification and tests

On Windows, the complete container verification sequence is:

```powershell
./scripts/verify-containers.ps1
# Skip the paid DeepSeek smoke test when only infrastructure checks are needed:
./scripts/verify-containers.ps1 -SkipPaid
```

This builds all local application/check images, starts the serving stack, runs tests and
retrieval checks, optionally runs the bounded DeepSeek check, then restarts the serving API
and compares existing historical runs/reports. The one-shot collector/processor entrypoints
are checked with `help`; the existing corpus is not recollected or overwritten. Evidence is
written to `docs/evidence/container_stack_verification.json` only after all steps succeed.

No model usage for retrieval checks:

```powershell
docker compose -f docker-compose.local.yml run --rm --build verify-retrieval
```

Paid bounded memory test (three runs, each one round/one accepted paper, at most six API attempts):

```powershell
docker compose -f docker-compose.local.yml run --rm --build verify-memory
```

This runner starts/restarts its own private API child INSIDE the verification container,
using the same uv environment and mounted database. MCP is another container addressed by
service DNS. No host process, Docker socket, or key file is mounted into the verifier.
New evidence goes to `docs/evidence/container_memory_verification.json` and
`container_retrieval_verification.json`, preserving the earlier native evidence files.

```powershell
docker compose -f docker-compose.local.yml run --rm --build api-tests
docker compose -f docker-compose.local.yml run --rm --build repo-checks
docker compose -f docker-compose.local.yml run --rm --build repo-checks hadolint Dockerfile.checks src/api-service/Dockerfile
```

For Windows developer checks only, uv creates/syncs the root tool environment:

```powershell
uv run --locked --no-default-groups --group test pytest tests -q
uv run --locked --no-default-groups --group lint ruff check src tests scripts
```

Hadolint's binary package is Linux/macOS-only; its uv dependency has a Windows exclusion.
Use the Linux checks container for hadolint. No manually assembled runtime requirements file
is used by any supported startup path.

## Verification status of this change

Verified on this Windows host on 2026-10-17 after Docker Desktop was installed: Linux Engine
29.8.2 and Compose 5.6.0. All nine local image targets and the optional DVC image built.
MCP, API and the production frontend are running; collector/processor and checks are one-shot
jobs, not persistent services. The alternate PostgreSQL/server-Chroma stack was not started:
the local stack retains the existing SQLite and embedded Chroma data without migration.

Inside containers, 65 API tests and 11 repository tests passed (API coverage 90%); Ruff and
hadolint passed. Five Python service/tool images reported uv 0.13.0, Python 3.12.15 and
`sys.prefix=/opt/venv`. The test image explicitly loads `pytest_cov` with plugin autoload off.
The repository-check image includes the public `.env.example`; real `.env` files stay excluded.

HTTP RAG and all six MCP tools passed against the existing 15-paper corpus. Three real
DeepSeek `deepseek-flash` reviews completed using nine actual API attempts, with reported
usage of 12,417 input and 2,042 output tokens. Same-project memory reuse, cross-project
isolation, `needs_split` before paid requests, resume and concurrent-resume HTTP 409 passed.
The private verifier API and the actual serving API were both restarted. All three original
and three new reports survived; 29 original non-database corpus files retained their hashes.
SQLite/Chroma database files can change through normal reads/writes and were not asserted
byte-identical. Collector/processor `help` and DVC `--version` passed; no corpus rebuild or
DVC cloud push/pull was performed.

Evidence: [stack verification](evidence/container_stack_verification.json),
[RAG/MCP](evidence/container_retrieval_verification.json),
[real DeepSeek memory](evidence/container_memory_verification.json),
[uv runtime](evidence/container_uv_runtime.json),
[API tests](evidence/container_api_tests.txt),
[repository tests](evidence/container_repository_tests.txt).
The older native verification and pre-install configuration audit remain historical records.

References: [uv locked synchronization](https://docs.astral.sh/uv/concepts/projects/sync/),
[Compose one-off containers](https://docs.docker.com/reference/cli/docker/compose/run/).

Configuration audit: 11 repository checks and 65 API tests passed in uv-locked environments;
all seven lockfiles, both official Compose schemas, Ruff and YAML checks passed.
Historical pre-install evidence: [container_uv_audit.json](evidence/container_uv_audit.json).
Use the container evidence above for the subsequent actual build/run results.
