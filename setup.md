# SurveyScout Setup Guide

Run SurveyScout locally with Docker and uv-managed Python environments. The commands below use PowerShell and must be run from the repository root.

## 1. Prerequisites

- Docker Desktop, running Linux containers, with Docker Compose available.
- Git, if you need to clone the repository.
- Internet access for initial image, package, and embedding-model downloads and for DeepSeek requests.

Host Python, Node.js, uv, a GPU, and Google Cloud credentials are not required for the default local setup. Python environments are built with uv inside Docker; the frontend uses Node inside its container.

Verify Docker:

```powershell
docker version
docker compose version
docker info --format '{{.OSType}}'
```

Expected: Docker client and server information, a Compose version, and `linux`.

## 2. Choose the correct deployment

| Configuration | Purpose |
|---|---|
| `docker-compose.local.yml` | Reuse existing paper files, SQLite, embedded Chroma, tasks, and memory |
| `docker-compose.yml` | Collect and process a new corpus using PostgreSQL and a separate Chroma service |

**For an existing installation with data to preserve, use `docker-compose.local.yml`.** Sections 3–11 describe this path. For a fresh checkout without data, follow section 12 instead after configuring the environment.

The two configurations use different databases but share default host ports. Switching configurations does not migrate data. A different Compose project name isolates named volumes, but not the same checkout's data bind mount or host ports.

The local path requires a complete existing dataset: the SQLite database, paper files, index manifests, chunks, and embedded Chroma files. A code checkout alone does not provide these. Transfer a consistent backup if restoring an installation; do not copy a live SQLite file alone or mix indexes from different snapshots.

## 3. Configure environment variables

Keep your existing `.env`. Create one only if it is missing:

```powershell
if (-not (Test-Path -LiteralPath .env)) {
    Copy-Item -LiteralPath .env.example -Destination .env
}
```

Configure these settings privately:

```dotenv
LLM_PROVIDER=deepseek
RELEVANCE_PROVIDER=llm
EMBEDDER=minilm
CARD_PROVIDER=heuristic
GRAPH_EXTRACTOR=heuristic
PUBLIC_API_URL=http://localhost:9000
```

Preserve the existing values for:

- `DEEPSEEK_API_KEY`
- `DEEPSEEK_MODEL`
- `DEEPSEEK_BASE_URL`
- `DEEPSEEK_MAX_OUTPUT_TOKENS` and `DEEPSEEK_CONTEXT_WINDOW`

For a new installation, configure these using `.env.example` and the provider's current documentation. The key, endpoint, and model must correspond to the same provider configuration. Application context limits must not exceed the selected model's supported limits.

Do not commit `.env`, paste credentials into logs, or share expanded container environment output. Compose reads `.env` for interpolation; it does not copy that file into an image. Shell environment variables can override values in `.env`.

Google Cloud credentials are unnecessary for the default MiniLM and DeepSeek setup. Vertex embeddings and DVC/GCS are optional components.

## 4. Build and start the local stack

Validate configuration without printing resolved credentials:

```powershell
docker compose -f docker-compose.local.yml config --quiet
```

Build and start:

```powershell
docker compose -f docker-compose.local.yml up --build --detach --wait
```

Inspect all containers, including completed jobs:

```powershell
docker compose -f docker-compose.local.yml ps --all
```

Expected states:

| Service | Expected state |
|---|---|
| `graph-index` | Exited with code `0` |
| `mcp-service` | Running and healthy |
| `api-service` | Running and healthy |
| `frontend-app` | Running and healthy |

`graph-index` performs a one-time job, so successful exit is normal. This startup reuses existing data and refreshes the auxiliary graph index. It does not automatically recollect papers, regenerate all embeddings, run tests, or launch paid review verification.

## 5. Access the application

| Interface | Address |
|---|---|
| Application | [localhost:3000](http://localhost:3000) |
| Interactive API documentation | [localhost:9000/docs](http://localhost:9000/docs) |
| API health | [localhost:9000/health](http://localhost:9000/health) |
| Library health | [localhost:8080/health](http://localhost:8080/health) |
| MCP endpoint | [localhost:8080/mcp](http://localhost:8080/mcp) |

The MCP endpoint uses Streamable HTTP; it is not a normal webpage.

Check the model configuration and library status:

```powershell
Invoke-RestMethod 'http://localhost:9000/api/v1/status' |
    ConvertTo-Json -Depth 6
```

Confirm that the library contains papers, the graph is available, and the reported model matches your configuration. A successful health or status response does not prove that a real DeepSeek request succeeded.

## 6. Verify retrieval and MCP

Run a graph retrieval query:

```powershell
$searchBody = @{
    query = 'long context retrieval evaluation'
    k = 5
    mode = 'graph'
} | ConvertTo-Json

$result = Invoke-RestMethod `
    -Method Post `
    -Uri 'http://localhost:9000/api/v1/search' `
    -ContentType 'application/json' `
    -Body $searchBody

$result.results |
    Select-Object arxiv_id, title, retrieval_mode, signals

$result.context
```

Expected: a nonempty list of papers and corresponding context. This confirms a retrieval flow, not factual accuracy of a research answer.

To verify the retrieval modes and all eight MCP tools:

```powershell
$verificationFile = "setup_retrieval_$(Get-Date -Format 'yyyyMMdd_HHmmss').json"

docker compose -f docker-compose.local.yml run --rm --build --no-deps `
    -e "VERIFY_OUTPUT_FILE=$verificationFile" `
    verify-retrieval
```

This check requires the serving stack to be running. It saves verification evidence under `docs/evidence` and does not run a paid DeepSeek review. The test also expects the corpus to contain material matching its sample queries and usable graph results.

## 7. Run a small DeepSeek review

Use **Search the library** for retrieval alone or **New review** for the research workflow.

The following API request creates a bounded review and incurs DeepSeek API usage. It limits the task to one search round, one accepted paper, eight logical LLM calls, and ten actual API attempts:

```powershell
$reviewBody = @{
    question = 'How is long-context retrieval in large language models evaluated?'
    project_id = 'setup-check'
    constraints = @{
        evidence_scope = 'Use available abstracts and clearly label missing information.'
    }
    retrieval = 'graph'
    max_rounds = 1
    k_per_query = 3
    max_cards = 1
    max_llm_calls = 8
    max_api_attempts = 10
} | ConvertTo-Json -Depth 4

$review = Invoke-RestMethod `
    -Method Post `
    -Uri 'http://localhost:9000/api/v1/reviews' `
    -ContentType 'application/json' `
    -Body $reviewBody

$review.run_id
```

Inspect progress; repeat this read while the task is running:

```powershell
$run = Invoke-RestMethod `
    "http://localhost:9000/api/v1/reviews/$($review.run_id)"

$run | Select-Object run_id, status, phase, error
$run.budget
```

Open the returned task from the application's history, or use `http://localhost:3000/runs/<run_id>` with its actual ID.

HTTP `202` means the task was accepted, not that generation succeeded. Check its final status, results, errors, and actual API usage. A small budget may produce a partial report. If credentials, quota, or the provider fail, report that failure separately from successful retrieval or automated tests.

## 8. Inspect memory and resume tasks

View project memory:

```powershell
Invoke-RestMethod `
    'http://localhost:9000/api/v1/projects/setup-check/memories' |
    ConvertTo-Json -Depth 10
```

Inspect contexts actually assembled for model calls:

```powershell
Invoke-RestMethod `
    "http://localhost:9000/api/v1/reviews/$($review.run_id)/contexts" |
    ConvertTo-Json -Depth 12
```

Use the same `project_id` for subsequent tasks that should share applicable memory. The current homepage does not submit a project ID, so separately created UI tasks are isolated by default. Memory selection also checks question scope, source version, role, status, and budget; sharing a project does not load every historical memory.

Resume an interrupted or failed task:

```powershell
Invoke-RestMethod `
    -Method Post `
    -Uri "http://localhost:9000/api/v1/reviews/$($review.run_id)/resume" `
    -ContentType 'application/json' `
    -Body '{}'
```

Budget-exhausted tasks may need larger limits through the resume options in the API documentation. Completed tasks are not resumed. Source-version changes may prevent an older task from resuming, while its saved report and evidence remain readable.

Completed checkpoints are reused. An external request that succeeded before its result was saved may be repeated and billed again. Creating a new task with shared project memory is different from resuming an existing task.

## 9. Run automated tests

```powershell
docker compose -f docker-compose.local.yml run --rm --build api-tests

docker compose -f docker-compose.local.yml run --rm --build repo-checks
```

These tests run inside Docker using uv-built environments and do not make paid model calls. They do not validate a real DeepSeek request.

The Python production images may not contain the uv executable: uv builds the locked environment during image construction, and the runtime image receives that environment. Next.js dependencies are installed with `npm ci` inside its image.

## 10. Stop and restart safely

Prefer completing active reviews before maintenance.

Stop while preserving data:

```powershell
docker compose -f docker-compose.local.yml down
```

Start again:

```powershell
docker compose -f docker-compose.local.yml up --detach --wait
```

After changing code or `.env`:

```powershell
docker compose -f docker-compose.local.yml up --build --detach --wait
```

A simple container restart does not apply changed environment variables. Frontend API URL changes require rebuilding.

Keep `data/` and `.env`. `down` without `-v` retains named volumes, and bind-mounted data remains. Avoid `down -v`, volume pruning, or deleting database files during troubleshooting.

## 11. Troubleshooting

Read service logs:

```powershell
docker compose -f docker-compose.local.yml logs --tail 100 `
    graph-index mcp-service api-service frontend-app
```

| Problem | Action |
|---|---|
| Docker daemon unavailable | Start Docker Desktop and confirm Linux containers |
| Port occupied | Identify the owner before stopping anything; do not stop unrelated services |
| Graph initialization fails | Inspect graph logs and confirm the existing chunks and indexes are present |
| SQLite or Chroma access error | Check mount permissions and avoid concurrent MCP instances using the same embedded files |
| DeepSeek authentication error | Verify the private key, endpoint, and model; recreate API after edits |
| Rate limit or timeout | Inspect the recorded error before launching another paid run |
| Frontend cannot reach API | Check API health and browser-accessible `PUBLIC_API_URL`; rebuild frontend if needed |
| Resume returns `409` | Check task status, worker lease, provider compatibility, and source version |
| Dependency lock mismatch | Resolve the intended dependency change; do not delete lockfiles as a workaround |

Do not share raw credential values while diagnosing configuration problems.

## 12. Fresh installation without an existing corpus

Use a separate new checkout with no research history to preserve and with the default ports free:

```powershell
git clone --branch wenhaozhang https://github.com/WHZ2003/AC215_SurveyScout.git
Set-Location AC215_SurveyScout
```

Configure `.env` as described in section 3. Cloning retrieves committed remote code, not another machine's local modifications, private configuration, or runtime data.

Start the full pipeline:

```powershell
docker compose -p surveyscout-fresh up `
    --build --detach --wait --wait-timeout 1800
```

This uses `docker-compose.yml` to collect and process a new corpus with PostgreSQL and a separate Chroma service. The default collection requests up to 500 papers from 2024 in cs.CL/cs.LG. arXiv collection does not require an API key; the optional Semantic Scholar reference collection can use `S2_API_KEY` and may encounter rate limits.

The pipeline does not restore another installation's exact dataset, tasks, or memory. Initial downloads and collection may take longer than the wait timeout; inspect progress rather than deleting data.

Monitor in another terminal:

```powershell
docker compose -p surveyscout-fresh logs --follow `
    data-collector data-processor

docker compose -p surveyscout-fresh ps --all
```

Collector and processor should exit with code `0`; database and serving services should become healthy. The application addresses and manual HTTP checks above are the same. The local verification services shown earlier belong to the local Compose configuration; do not start that second stack alongside this one.

Continue using the same Compose project name for operations on this installation:

```powershell
docker compose -p surveyscout-fresh down
docker compose -p surveyscout-fresh up --detach --wait --wait-timeout 1800
```
