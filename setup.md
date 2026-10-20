# SurveyScout Setup Guide

Run SurveyScout with the standard `docker-compose.yml` stack and uv-managed Python environments. The commands below use PowerShell and must be run from the repository root.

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

## 2. Get the project

For a new installation, clone the `milestone2` branch into a new directory:

```powershell
git clone --branch milestone2 https://github.com/WHZ2003/AC215_SurveyScout.git
Set-Location AC215_SurveyScout
```

If you already have a checkout configured for the standard stack, open its repository root instead. Cloning retrieves committed remote code, not another machine's private configuration, runtime data, or uncommitted changes.

The standard stack collects and processes papers, stores metadata and research memory in PostgreSQL, and stores vectors in a separate Chroma service. Use a fresh checkout for a new deployment rather than repurposing an unrelated data-bearing installation. Starting this stack does not restore another installation's exact dataset, tasks, or memory.

Keep host ports 3000, 8080, 9000, and 8001 available. Compose uses the project name `surveyscout` by default; use the same project identity on subsequent starts to reuse its named volumes. Changing the project name does not isolate a shared data bind mount or host ports.

## 3. Configure environment variables

Keep your existing `.env`. Create one only if it is missing:

```powershell
if (-not (Test-Path -LiteralPath .env)) {
    Copy-Item -LiteralPath .env.example -Destination .env
}
```

**Without an API key, keep the defaults of `.env.example`.** `LLM_PROVIDER=auto` and
`RELEVANCE_PROVIDER=auto` pick the first provider whose key is set and otherwise run every step
offline, so the whole stack starts and the app works with no key at all.

To use DeepSeek, set `DEEPSEEK_API_KEY` first, then configure these settings privately:

```dotenv
LLM_PROVIDER=deepseek
RELEVANCE_PROVIDER=llm
EMBEDDER=minilm
CARD_PROVIDER=heuristic
GRAPH_EXTRACTOR=heuristic
PUBLIC_API_URL=http://localhost:9000
```

`LLM_PROVIDER=deepseek` without `DEEPSEEK_API_KEY` stops the API at startup
(`DEEPSEEK_API_KEY is required`), and the frontend then never starts.

Preserve the existing values for:

- `DEEPSEEK_API_KEY`
- `DEEPSEEK_MODEL`
- `DEEPSEEK_BASE_URL`
- `DEEPSEEK_MAX_OUTPUT_TOKENS` and `DEEPSEEK_CONTEXT_WINDOW`

For a new installation, configure these using `.env.example` and the provider's current documentation. The key, endpoint, and model must correspond to the same provider configuration. Application context limits must not exceed the selected model's supported limits.

Do not commit `.env`, paste credentials into logs, or share expanded container environment output. Compose reads `.env` for interpolation; it does not copy that file into an image. Shell environment variables can override values in `.env`.

Google Cloud credentials are unnecessary for the default MiniLM and DeepSeek setup. Vertex embeddings and DVC/GCS are optional components.

## 4. Build and start the pipeline

Validate configuration without printing resolved credentials:

```powershell
docker compose config --quiet
```

Build and start:

```powershell
docker compose up --build --detach --wait --wait-timeout 1800
```

Inspect all containers, including completed jobs:

```powershell
docker compose ps --all
```

Expected states:

| Service | Expected state |
|---|---|
| `postgres` | Running and healthy |
| `chromadb` | Running and healthy |
| `data-collector` | Exited with code `0` |
| `data-processor` | Exited with code `0` |
| `mcp-service` | Running and healthy |
| `api-service` | Running and healthy |
| `frontend-app` | Running and healthy |

Collector and processor are batch jobs, so successful exit is normal. The collector obtains papers and optional citation records. Once collection completes and PostgreSQL/Chroma are healthy, the processor builds the paper library, SQL tables, chunks, embeddings, vector index, and graph index. MCP, API, and frontend start after their dependencies are ready.

The default collection requests up to 500 papers from 2024 in cs.CL/cs.LG. arXiv collection does not require an API key; optional Semantic Scholar reference collection can use `S2_API_KEY` and may encounter rate limits. The default MiniLM and heuristic processing configuration does not make paid generation calls during preparation.

Follow progress in another terminal:

```powershell
docker compose logs --follow data-collector data-processor
```

The first start builds images, downloads the embedding model, and processes data. Initial downloads and external rate limits may exceed the wait timeout; inspect progress rather than deleting data. Subsequent starts can reuse cached stages where the implementation determines that their inputs are unchanged. Changed collection or processing settings can rebuild the active library and indexes.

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

To record a retrieval example using the standard stack's tool container:

```powershell
docker compose run --rm --build --no-deps retrieval-example
```

This command requires the serving stack to be running. It queries hybrid, semantic, and keyword retrieval through the API and MCP, then writes `docs/retrieval_example.md`, replacing that example if it already exists. It does not run a paid DeepSeek review or test every MCP tool. The manual graph query above checks the graph retrieval path separately.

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
docker build --target dev -t surveyscout-api-tests src/api-service
docker run --rm -e LLM_PROVIDER=offline -e RELEVANCE_PROVIDER=offline surveyscout-api-tests

docker build -f Dockerfile.checks -t surveyscout-repo-checks .
docker run --rm surveyscout-repo-checks
```

These standalone test images use uv-built environments and do not mount the running application's data. They do not make paid model calls or validate a real DeepSeek request. The API image uses the Dockerfile's `dev` target, while the repository check image uses `Dockerfile.checks`.

The Python production images may not contain the uv executable: uv builds the locked environment during image construction, and the runtime image receives that environment. Next.js dependencies are installed with `npm ci` inside its image.

## 10. Stop and restart safely

Prefer completing active reviews before maintenance.

Stop while preserving data:

```powershell
docker compose down
```

Start again:

```powershell
docker compose up --detach --wait --wait-timeout 1800
```

After changing code or `.env`:

```powershell
docker compose up --build --detach --wait --wait-timeout 1800
```

A simple container restart does not apply changed environment variables. Frontend API URL changes require rebuilding.

Keep `data/` and `.env`. `down` without `-v` retains named volumes, and bind-mounted data remains. Avoid `down -v`, volume pruning, or deleting database files during troubleshooting.

The `postgres_data` volume contains SQL metadata and research state/memory; `chroma_data` contains vectors; `model_cache` contains downloaded models. Raw snapshots, paper files, and processing manifests are in the bind-mounted `data/` directory. Retaining only `data/` is not a complete backup of this stack. A new `up` may rerun batch jobs, so keep collection settings unchanged when the intent is simply to restart the same deployment.

## 11. Troubleshooting

Read service logs:

```powershell
docker compose logs --tail 100 `
    postgres chromadb data-collector data-processor mcp-service api-service frontend-app
```

| Problem | Action |
|---|---|
| Docker daemon unavailable | Start Docker Desktop and confirm Linux containers |
| Port occupied | Identify the owner before stopping anything; do not stop unrelated services |
| Collection or processing fails | Inspect collector/processor logs, network access, rate limits, and write permissions on the data mount |
| Graph initialization fails | Inspect processor logs and confirm chunking and graph construction completed |
| PostgreSQL or Chroma connection error | Check database health, matching database credentials, and Compose network connectivity |
| DeepSeek authentication error | Verify the private key, endpoint, and model; recreate API after edits |
| Rate limit or timeout | Inspect the recorded error before launching another paid run |
| Frontend cannot reach API | Check API health and browser-accessible `PUBLIC_API_URL`; rebuild frontend if needed |
| Resume returns `409` | Check task status, worker lease, provider compatibility, and source version |
| Dependency lock mismatch | Resolve the intended dependency change; do not delete lockfiles as a workaround |

Do not share raw credential values while diagnosing configuration problems.
