# Graph retrieval and persistent research memory

Graph-assisted retrieval shares the review workflow, persistent memory and evidence checks
with the other retrieval modes. Graph links generate candidates; they do not automatically
accept a paper or verify a claim.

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

The graph lives in the same PostgreSQL database as the library and the review memory, next
to the Chroma vectors. No additional graph database or memory service is required.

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

The pipeline extracts concepts with a deterministic heuristic, with no LLM calls. The optional
OpenAI extractor (`GRAPH_EXTRACTOR=openai`) is not required by DeepSeek reviews.

## Build and use the graph

`make run` builds the graph as the last step of the data-processor; unchanged inputs are
reused. To rebuild only the graph on existing data:

```bash
docker compose run --rm --no-deps data-processor graph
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

Automated tests use temporary data and provider fakes; `make check` runs every suite, and
`make test-images` runs them inside each service's dev image. With the stack running,
`make retrieval-example` records one retrieval, and a request to `POST /api/v1/search` with
`"mode": "graph"` checks the graph path.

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
