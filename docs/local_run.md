# Native Windows run with Gemini

This local mode runs the existing services without Docker: SQLite replaces PostgreSQL, and
Chroma uses a persistent directory under `data/chromadb-local`. It does not verify the Docker
deployment. The frontend runs Next.js in development mode. All listeners bind to localhost.

## Private configuration

In the git-ignored root `.env` file, set:

```dotenv
GEMINI_API_KEY=your-key
GEMINI_MODEL=gemini-3.5-flash
LLM_PROVIDER=gemini
RELEVANCE_PROVIDER=llm
EMBEDDER=minilm
CARD_PROVIDER=heuristic
```

Gemini handles planning, relevance decisions and report generation. MiniLM embeds documents
and queries locally; existing heuristic paper cards are reused. Gemini uses the Developer API,
not Vertex AI. `GCP_PROJECT` may be empty and `SECRETS_DIR` can remain at its default: neither
is needed for this local mode. Do not commit `.env` or print its contents in logs.

`auto` also selects Gemini when `GEMINI_API_KEY` is set. The initially tested 2.5 Flash model
returned a 404 explaining it was unavailable to new users; 3.5 Flash was verified with this key.
The REST integration uses JSON Schema output and validates responses with Pydantic. Temporary
429/5xx failures receive at most two retries. Requests are serialized and spaced at least
12 seconds apart (`GEMINI_MIN_INTERVAL_SECONDS`), with bounded waits for rate-limit retries.
The harness budget counts logical model calls; retries may create additional HTTP requests.

## Start and stop (the prepared environment)

Run these commands from the repository root in PowerShell 7:

```powershell
./scripts/start-local.ps1
```

- App: http://localhost:3000
- API documentation: http://localhost:9000/docs
- MCP: http://localhost:8080/mcp
- Logs: `.local/api.*.log`, `.local/mcp.*.log`, `.local/frontend.*.log`

```powershell
./scripts/start-local.ps1 -Stop
```

The launcher records process IDs and start times, and refuses occupied ports. Restart it after
changing `.env` or backend code. Review runs live in API process memory, so restarting clears
the review list. The saved verification JSON and the paper library remain on disk.

## Rebuild the demonstration corpus

The arXiv search API returned HTTP 429 during setup. The demo therefore uses 15 explicitly
listed real papers downloaded from public arXiv abstract pages, including RAG, DPR, Self-RAG,
Lost in the Middle, LongBench and RULER. This is a smoke-test corpus, not a representative
evaluation set or the older 500-paper dataset. HTML metadata does not supply categories to
this collector, so use author/year filters for the demo; category filtering returns no hits.

Semantic Scholar reference collection succeeded after rate-limit retries: 1,048 citation edges,
including 44 edges between papers in the demo library. The pipeline produces 32 MiniLM chunks.

Stop the services before rebuilding:

```powershell
$env:PYTHONUTF8 = '1'
.local/venv/Scripts/python.exe scripts/collect_demo.py
.local/venv/Scripts/python.exe scripts/local_runtime.py collector references --limit 15
.local/venv/Scripts/python.exe scripts/local_runtime.py processor all
./scripts/start-local.ps1
.local/venv/Scripts/python.exe scripts/verify_local.py
```

`collect_demo.py` caches downloaded HTML under `.local/arxiv-html` and writes normal versioned
snapshots using the collector's existing code. No synthetic paper records or citation edges
are inserted. Raw snapshots, database files and local environments are git-ignored.

## Verification artifacts

Verified on 2026-10-16: the homepage and browser search work, the HTTP RAG response includes
real retrieved context, and all six MCP tools return valid results. The six Python suites pass
127 tests (23 common, 24 collector, 23 processor, 18 MCP, 31 API, 8 repository checks).

Gemini authentication and one schema-constrained relevance request succeeded. However, full
review attempts encountered 503 and then persistent 429 responses even after pacing/retries.
The latest saved review has status `failed`; full Gemini report generation is **not verified**.
The API remains configured for Gemini, without silently switching to offline generation. Check
the key's model quota/billing in Google AI Studio before running larger reviews. RAG search and
MCP library tools do not call Gemini and remain available independently.

- `docs/evidence/local_verification.json`: HTTP health checks, actual RAG query/context, and
  outputs from all six MCP tools (including graph and metadata lookups).
- `docs/evidence/local_gemini_review.json`: the saved end-to-end Gemini review result.
- `docs/images/local_rag_search.jpg`: the actual browser search with LongBench/RULER results.
- `docs/evidence/local_tests.txt`: results of the six Python test suites in the native runtime.

The prepared runtime is `.local/venv` with Python 3.12 in `.local/python`. Python dependencies
were installed together for native execution, so this is separate from the per-service locked
container environments. The frontend dependencies were installed with `npm ci`.

For a fresh machine, use the main Docker instructions or create the native environment with
Python 3.12 and `uv`, install the service dependencies into it, then run the commands above.
The native verification does not establish PostgreSQL or container build correctness.

Gemini API reference: https://ai.google.dev/gemini-api/docs/generate-content/structured-output
