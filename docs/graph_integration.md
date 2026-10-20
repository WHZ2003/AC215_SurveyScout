# Graph retrieval integrated with persistent research memory

This integration uses `origin/ziheng` at
`98609db92670878306ed3abe4a143a776ffc3b1a` as its application baseline and imports the
graph indexing and retrieval components from `origin/yuhui` at
`3bbcf37a9f2a9b286048b6d1be1662dcea8eff5f`. The integration targets `wenhaozhang`.
Its original base commit is
`452261cf7461a7b1f0a385045ca137bcdbd4cd96`.

## What is combined

- Ziheng's batch relevance screening across all subtopics, quotation matching,
  synthesis budget reservation, `partial` recovery, BM25/hybrid retrieval, semantic
  chunking option, citation collection improvements, and uv multi-stage images.
- The existing four memory layers, ContextBuilder, persistent checkpoints, leases,
  project isolation, constraint history, source freshness checks and DeepSeek provider.
- Yuhui's normalized concepts, concept and citation edges, deterministic communities,
  cached extraction, graph search, community filtering and related-paper traversal.

Yuhui's older in-memory run store and review loop are not used. Graph neighborhoods
generate candidates; the existing relevance classifier still judges their fit to each
subtopic. A graph connection never automatically accepts a paper or verifies a claim.

## One retrieval interface

Both HTTP `POST /api/v1/search` and the review's `RunConfig.retrieval` dispatch to
MCP `search_papers`, then `Library.retrieve`. The standalone MCP `graph_search`
tool is a compatibility wrapper around that same implementation.

| Mode | Ranking |
|---|---|
| `semantic` | Query embedding and nearest chunks in the existing Chroma index |
| `keyword` | BM25 over titles and abstracts |
| `hybrid` | Reciprocal rank fusion (RRF) of semantic and BM25 rankings; optional citation expansion |
| `graph` | RRF of semantic, BM25 and matched concepts, followed by one-hop graph expansion and final RRF |
| `vector` | Legacy input alias, normalized to `semantic` |

API defaults remain `hybrid` for compatibility. The New review UI explicitly defaults
to `graph`, with all four modes selectable. Existing runs keep their saved retrieval mode.

Graph search ranks a pool of `max(3*k, 20)` candidates per signal, takes five initial
seeds and optionally follows their concept/citation edges. All signals apply the
same year and primary-category filters. `expand_graph=false` disables the graph
hop while retaining concept matching. RRF scores are ranking scores, not probabilities.

Results include `retrieval_mode`, `found_by`/`signals`, matched `concepts`,
`related_to`, a source snippet, and applicable similarity/BM25 scores. Review Cards
persist the selected paper's `retrieval_signals`, `matched_concepts` and `related_to`.
These describe retrieval provenance, not factual support.

The eight MCP tools are `search_papers`, `graph_search`, `grep_papers`, `read_paper`,
`filter_papers`, `get_neighbors`, `list_communities`, and `library_stats`.
`filter_papers` accepts `community`; `get_neighbors` accepts `relation="related"`.

## Data and memory boundaries

The local stack uses the existing `data/library.sqlite`, paper Markdown files and
embedded Chroma. The full pipeline also supports PostgreSQL and Chroma server.
No additional graph database or memory service is required.

| Responsibility | Storage and lifecycle |
|---|---|
| L1 evidence | Original abstracts/library entries and versioned references in `review_sources`; paper files remain authoritative input |
| L2 task state | `review_runs` and `review_artifacts`; checkpoint results and state are committed together |
| L3 project memory | `project_memories`; scope, source version, validity and verification status are retained |
| L4 working context | ContextBuilder selections stored as artifacts; assembled separately for each actual model call |
| Graph index | `concepts`, `paper_concepts`, `paper_edges`, `communities`, `paper_communities`, plus `data/processed/graph.json` and concept caches |

Graph tables are auxiliary retrieval structures. The `graph` processor command updates
only those tables and its caches. It does not replace paper, citation, card, run or memory
rows and does not regenerate embeddings.

`RunState.source_version` keeps the pre-graph library fingerprint so unchanged evidence
and memories can be reused across hybrid and graph runs. Graph runs separately persist
`retrieval_version`; a changed graph blocks recovery of that graph run and asks for a
new run. Historical non-graph runs do not acquire a graph dependency.

Different retrieved snippets of the same paper are parallel views, not source revisions.
The integration fixes source invalidation so switching chunks or retrieval modes cannot
mark another project's snippet-based memory stale. Canonical abstract/library-entry
changes still invalidate matching older evidence; snapshot and scope checks still apply.

The local bootstrap uses deterministic heuristic concept extraction, with no additional
LLM calls. The optional imported OpenAI extractor remains available to the full processor,
but is not used by the local bootstrap or required by DeepSeek reviews.

## Run with existing local data

Keep the current `.env` and `data/` directory. From the repository root:

```bash
docker compose -f docker-compose.local.yml up --build -d --wait
```

The one-shot `graph-index` service runs `graph --extractor heuristic` against the existing
chunks; unchanged graph inputs are cached. MCP starts after that succeeds, then API and UI.
No collection, library replacement or embedding rebuild is part of this local command.

- UI: <http://localhost:3000>
- API docs: <http://localhost:9000/docs>
- MCP: <http://localhost:8080/mcp>

All Python environments are built with `uv sync --locked` into `/opt/venv` inside Docker.
Production images copy that environment and omit uv and test tools; `dev` targets include
them. The frontend uses its existing locked Node build.

For a one-off graph refresh:

```bash
docker compose -f docker-compose.local.yml run --rm --no-deps graph-index
```

Start a graph review using `POST /api/v1/reviews`, for example:

```json
{
  "question": "How do LongBench and RULER evaluate long-context language models?",
  "project_id": "long-context-study",
  "retrieval": "graph",
  "max_rounds": 1,
  "k_per_query": 3,
  "max_cards": 1,
  "max_llm_calls": 12,
  "max_api_attempts": 16
}
```

Use `GET /api/v1/reviews/{run_id}` for state,
`GET /api/v1/reviews/{run_id}/contexts` for context selections and
`GET /api/v1/projects/{project_id}/memories` for project memory.
Recover an interrupted/partial run with `POST /api/v1/reviews/{run_id}/resume`.
Increase `max_llm_calls`, `max_api_attempts` or `input_token_budget` only as needed;
starting a new review creates a distinct task.

## Reproducible verification

Automated tests use temporary data and provider fakes. Runtime checks use the existing
corpus and, separately, real bounded DeepSeek requests. These are different evidence.

```bash
docker compose -f docker-compose.local.yml run --rm --build api-tests
docker compose -f docker-compose.local.yml run --rm --build repo-checks
docker build --target dev -t surveyscout-integration-mcp-tests -f src/mcp-service/Dockerfile src
docker run --rm surveyscout-integration-mcp-tests
docker build --target dev -t surveyscout-integration-processor-tests -f src/data-processor/Dockerfile src
docker run --rm surveyscout-integration-processor-tests
docker compose -f docker-compose.local.yml run --rm --build -e VERIFY_OUTPUT_FILE=graph_retrieval_verification.json verify-retrieval
```

The following check makes paid calls: three reviews, each limited to 12 logical calls,
16 actual attempts, one search round and one accepted paper. It tests a budget refusal,
resume, a conflicting resume request, restart persistence, same-project reuse and
different-project isolation:

```bash
docker compose -f docker-compose.local.yml run --rm --build -e VERIFY_RETRIEVAL_MODE=graph -e VERIFY_MAX_CALLS=12 -e VERIFY_MAX_ATTEMPTS=16 -e VERIFY_OUTPUT_FILE=graph_memory_verification.json verify-memory
```

`scripts/verify_data_preservation.py` compares a backup and current SQLite database
read-only, requiring every original row to remain present while permitting new rows/tables.
Use read-only Docker mounts for `--before` and `--after`, and a writable `--output` path.

## Local validation results, 2026-10-20

All automated suites ran in Docker environments installed with the existing uv locks:

| Suite | Passed | Coverage |
|---|---:|---:|
| API, memory, providers and review workflow | 99 | 91.88% |
| MCP and unified graph retrieval | 31 | 96.02% |
| Processor, graph construction and data preservation | 43 | 98.25% |
| Common schemas, concepts and embeddings | 35 | 99.65% |
| Collector | 27 | 98.48% |
| Repository configuration | 13 | n/a |
| **Total** | **248** | |

Ruff lint/format, strict YAML lint, pyproject validation, all seven uv lock checks and
Hadolint passed. The production frontend built successfully. MCP, API and frontend
are healthy; graph-index exits successfully and reuses its cache on subsequent startup.

The existing corpus has 15 papers, 32 chunks and 1,048 citation rows. The added graph has
655 concepts, 682 paper/concept memberships, 120 directed edge rows (60 undirected
relation pairs), and three communities. Live HTTP checks exercised every mode and the
`vector` alias; all eight actual MCP tools returned results.

Three real official-API `deepseek-flash` reviews completed with model-written reports:

| Run | Project relationship | API attempts | Accepted papers | Report sections |
|---|---|---:|---:|---:|
| `2e0f8a0785e6` | first run | 7 | 1 | 4 |
| `208f33a4b932` | same project | 6 | 1 | 3 |
| `5c52aafe46ce` | different project | 6 | 1 | 3 |

The total was 19 attempts, 38,394 input tokens and 5,837 output tokens as reported by
the provider. The first run initially stopped at `needs_split` with zero paid attempts,
then resumed with a larger context budget. Concurrent resume returned HTTP 409.
Restarting its owned API process preserved the report exactly.

The first run recorded the user constraint “Describe abstract-level evidence only; do not
invent full-text results.” as memory `60e668baa35f4fe9b0fe0339a89b3d09`.
The second run inherited it and included its ID in all six actual context selections.
The isolated project's six selections included it zero times.

The post-run audit caught the pre-existing snippet invalidation bug described above.
Its 11 accidental status changes were restored from the pre-integration backup with guards
requiring that only `status`/`updated_at` had changed. The fixed production image then
replayed all 29 stored snippet versions without changing any of the 143 memory rows.
This final regression required no further model calls.

Every original SQL row is retained: nine old runs, 123 old memories, 376 old artifacts,
42 old source versions and the complete paper library. Verification added three runs,
20 memories, 94 artifacts and one snippet source. The exact original vector IDs, text,
metadata and values also match; Chroma rewrote an internal HNSW length file on opening,
so internal index-file bytes are not used as proof of corpus equality.

See the `graph_*` files in [evidence](evidence/README.md) for actual outputs, the final
data comparison, the snippet regression and the vector comparison. Earlier branch
evidence is labeled separately. The private `.env` remains unchanged and ignored.

## Limits

- This is concept/citation graph-assisted retrieval, not full entity-relation extraction
  or global community-summary GraphRAG.
- Current evidence is abstract-level. Matching an extracted quotation establishes text
  presence; it does not establish that the entire model claim follows from that quotation.
- No retrieval-quality benchmark here establishes that graph mode improves accuracy.
  Heuristic phrase matching and the tiny local corpus can create noisy graph links.
- Existing token estimates remain conservative estimates, not an exact DeepSeek tokenizer.
  Required material still over budget returns `needs_split`; evidence is not silently cut.
- External calls may repeat after a crash before checkpoint persistence. Saved uncertainty,
  bounded attempts and idempotent completed results are retained.
- API-managed project identity is a scope boundary, not an authentication system.
