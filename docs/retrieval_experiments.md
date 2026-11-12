# Qwen dense+sparse retrieval experiments

The default remains the milestone2 BM25 + MiniLM + Chroma hybrid. Experiments are opt-in,
use separate files and caches, and do not rewrite `processed/index.json`, the Chroma
collection, the preserved v1 release, or the source SQLite corpus. The review harness
continues to use its existing default; this addition exposes experimental retrieval
through `search_papers`, `/api/v1/search`, and a separate evaluation CLI.

The exact backend is a correctness reference, not a production ANN replacement.

## Bounded live pilot

`processor.pilot` creates a train-only candidate pool before generating paid embeddings.
It samples five training surveys with seed 215, includes their complete gold union, adds
up to 100 SQLite FTS5 candidates per query and 200 random papers, and freezes shared
600-character chunks with 60-character overlap. Candidates are shared by every profile.
**Because the pool includes gold and lexical candidates, its metrics cannot establish
full-corpus retrieval quality or justify replacing the baseline.** Validation and test
queries remain unused. The generation guard limits a pilot to 5,000 chunks, two million
characters and ten queries. These are workload bounds, not a currency spending limit.

From `src/data-processor`, after inspecting the prepared manifest:

```powershell
.\.venv\Scripts\python.exe -m processor.pilot prepare --root ../../data/experiments/qwen-pilot-v1 --corpus ../../data/interim/corpus.sqlite --dataset ../../data/processed/v1
.\.venv\Scripts\python.exe -u -m processor.pilot run --root ../../data/experiments/qwen-pilot-v1 --cache ../../data/experiments/embedding-cache --env-file D:/path/to/.env --model-dir ../../.local/models/minilm --allow-paid-api
```

The pilot explicitly loads the supplied dotenv file without copying or printing the key.
It generates MiniLM locally first, then Qwen, publishes the bundle and evaluates cached
queries. `usage.json` deduplicates provider-reported token usage by request ID across the
cache, including any earlier smoke requests; this is not a billing invoice. The standard
experiment CLI remains cache-only unless its generation flags are supplied.

## Profiles and scoring

| Profile | First route | Second route |
|---|---|---|
| `baseline` | Original whole-paper BM25 | Original MiniLM/Chroma |
| `S1` | BM25 | — |
| `S2` | MiniLM dense | — |
| `S3` | Qwen sparse | — |
| `S4` | Qwen dense | — |
| `H1` | BM25 | MiniLM dense |
| `H2` | BM25 | Qwen dense |
| `H3` | Qwen sparse | MiniLM dense |
| `H4` | Qwen sparse | Qwen dense |

All eight controlled profiles use identical title + abstract chunks. Dense scoring is
exact cosine similarity; sparse scoring is a CSR matrix inner product over the returned
vocabulary indices. Qwen sparse is a learned lexical representation, **not BM25**.
For each route, max chunk score determines the paper score, papers are deduplicated,
then the top `candidate_depth` papers enter unweighted RRF (`rrf_k=60`). Single-route
profiles retain the original score. Ties use paper/chunk IDs for deterministic ordering.
The result records individual scores, ranks, winning chunk, route provenance and bundle
version. Scores from different routes are not added or interpreted as probabilities.

The evaluator also records `A0_exact_reference`: whole-paper BM25 with the original
`max(2*k,20)` candidate depth and MiniLM exact search. It uses the experiment's shared
chunks and strict dates. It is **not a measurement of the unchanged production Chroma
ANN baseline**. `H4-H1` isolates the representation change under the controlled protocol;
comparison with actual production ANN is deferred.

## Frozen data and leakage controls

`prepare` adapts the preserved `data/interim/corpus.sqlite` and `data/processed/v1`.
It opens SQLite read-only and checks the release hashes, source snapshot, date range,
categories and paper count. It exports only papers and chunks; gold labels never enter
the embedding input. Each evaluation task uses only its `question` for retrieval.

Eligibility requires **published < cutoff AND updated < cutoff** and excludes every ID
in `excluded_survey_ids.json`. Optional primary-category/year filters apply before the
paper candidate limit. Missing dates fail closed when a cutoff is present. Gold outside
the eligible corpus causes an error instead of silently shrinking the recall denominator.
The original citation labels are weak, incomplete relevance judgments. Uncited papers
must not be interpreted as proven negatives; results measure citation recovery.

Chunk size and overlap are characters (defaults 1000/100). Experimental MiniLM generation
checks its actual tokenizer and rejects any input exceeding its 256-token limit, including
queries. Prepare smaller **shared** chunks if this occurs; do not silently truncate only
one model. Local MiniLM generation finishes before document calls to Qwen begin. The
production MiniLM behavior is unchanged.

## Commands from the repository root

Install the locked processor environment with `uv sync --project src/data-processor --locked`.
Choose a new output directory for each frozen version.

```powershell
uv run --project src/data-processor python -m processor.experiment prepare --corpus data/interim/corpus.sqlite --dataset data/processed/v1 --output data/experiments/inputs-v1

uv run --project src/data-processor python -m processor.experiment encode --prepared data/experiments/inputs-v1 --output data/experiments/qwen-v4-v1 --cache data/experiments/embedding-cache

uv run --project src/data-processor python -m processor.experiment encode-queries --bundle data/experiments/qwen-v4-v1 --dataset data/processed/v1 --split train --cache data/experiments/embedding-cache

uv run --project src/data-processor python -m processor.experiment evaluate --bundle data/experiments/qwen-v4-v1 --dataset data/processed/v1 --split train --cache data/experiments/embedding-cache --output ../AC215_SurveyScout_private/results/retrieval/train-v1
```

By default, both encoding commands are **cache-only**. Missing embeddings stop with an
error. After separate authorization, `--generate-minilm` permits local generation and
may download the ONNX model; `--allow-paid-api` permits Qwen generation with
`DASHSCOPE_API_KEY`. Neither flag is implicit in `make run`, `make pipeline`, `make test`
or `evaluate`. An ambient `SURVEYSCOUT_ALLOW_PAID_EMBEDDINGS=true` does not override the
CLI's missing flag, and evaluation always disables network generation.

`QWEN_EMBEDDING_ENDPOINT` selects the account's native DashScope region endpoint, not
the OpenAI-compatible endpoint. `QWEN_DIMENSION` defaults to 1024. The client requests
`output_type="dense&sparse"`, batches at most 10 texts, and separates `document` from
`query` encoding. It accepts native response `text_index` and `index`, restores input
order, validates dimensions/weights and retries transient errors at most four times.
See the [native API specification](https://help.aliyun.com/zh/model-studio/text-embedding-synchronous-api).
Custom query instructions are available through `QwenEmbedder(instruct=...)` and become
part of the frozen model contract; the CLI uses no custom instruction.

Cache keys include the model contract, endpoint, dimension, text type and text. Each
record has a checksum. Query and document caches cannot alias. Qwen records retain
request IDs and batch usage, which must be deduplicated by request ID for any future
cost accounting. Interrupted generation reuses completed cache entries. One writer
should own each cache/output directory at a time.

Bundles contain MiniLM/Qwen dense arrays, sparse weights, papers, chunks, source hashes,
runtime versions and encoder/evaluator source hashes. File checksums are verified on
load. Publication uses a `.building` directory and a final rename; existing outputs are
never overwritten. If publication is interrupted, inspect the `.building` directory and
choose a fresh output name. Caches remain reusable. The exact backend materializes
arrays and metadata in RAM; size it before a large run.

## Optional service use

Set `RETRIEVAL_EXPERIMENT_DIR` to an encoded bundle and `RETRIEVAL_CACHE_DIR` to its
embedding cache, using paths visible to the MCP process. Then send, for example:

```json
{
  "query": "retrieval augmented generation",
  "profile": "H4",
  "mode": "hybrid",
  "k": 20,
  "candidate_depth": 100,
  "cutoff_date": "2023-01-01",
  "excluded_ids": ["the-survey-id"]
}
```

Profiles require `mode=hybrid` and no citation expansion. Pre-cache queries with
`encode-queries` for offline service use. The default compose setup passes only the
bundle/cache locations and mounts data read-only: it does not pass a paid-access flag
or DashScope key. An explicitly configured standalone MCP service can opt into online
Qwen queries with `SURVEYSCOUT_ALLOW_PAID_EMBEDDINGS=true`; it also needs a writable cache.
MiniLM experiment queries remain cache-only.

The existing library must already be initialized for the service route. Bundles are
immutable and loaded once per path; select a new version directory or restart the MCP
service when changing the bundle. Omit `profile`, or set `profile="baseline"`, to use
the original retrieval path immediately. The experimental backend is not a new option
for the production `EMBEDDER` setting.

## Reports and experiment sequence

`evaluate` emits `report.json`, `per-query.jsonl` and `rankings.jsonl`, including raw
route rankings, retrieved chunks and matched gold. Metrics are macro Recall, binary
nDCG and zero-hit rate at 10/20/50/100. The primary comparison is H4 versus H1 on
Recall@20. Paired survey bootstrap uses 10,000 resamples and seed 215; H2-H1, H4-H2
and H4-A0-exact contrasts are also reported. Timings cover all four cached exact routes
together, not each profile's online latency, API calls, preprocessing or indexing.

Use train for integration/debugging, val to choose depth/RRF/chunk settings, freeze the
configuration, then run test once. Keep all profiles on the same bundle and eligible
corpus. A future paid pilot should verify native response shape, regional model access,
input limits, cache resumption and projected corpus cost before encoding the full data.
ANN migration, production reranking, end-to-end answer judging, price/latency benchmarking and any
claim that Qwen outperforms the baseline are outside this offline implementation.

Tests live in the common, processor, MCP and API suites and run with the existing
`make test` target. Synthetic fixtures cover all profiles, strict temporal filtering,
deduplication, scoring, cache corruption, failed batches/retries, tokenizer overflow,
default baseline compatibility and the complete offline bundle-to-report path.

## Controlled Cross-Encoder and query experiments

The optional `processor.controlled_rag` and `processor.controlled_validation` commands use
`src/data-processor/experiments/controlled-rag-v1.json`. They require prepared datasets,
existing local MiniLM and Cross-Encoder weights, and frozen embedding caches. They do not
download models or call paid APIs. Production BM25 + MiniLM retrieval remains unchanged.

From the repository root, inspect the required input paths before running a comparison:

```bash
uv run --project src/data-processor python -m processor.controlled_rag --help
uv run --project src/data-processor python -m processor.controlled_validation --help
```

The training command requires `--pilot`, `--repaired`, `--config`, `--model`, `--mini-model`,
`--embedding-cache` and `--output`. Validation additionally uses its own dataset, corpus and
frozen selection; its CLI lists the complete contract. Set `--output` outside the checkout,
for example `../AC215_SurveyScout_private/results/controlled-rag/run-01`.

The available comparisons include original MiniLM ranking, Cross-Encoder reranking,
cached MiniLM/Qwen candidate unions, and original-question/subquery variants. Keep candidate
construction independent of validation labels. Pool-constrained measurements and incomplete
citation gold do not establish full-corpus relevance or justify replacing the production baseline.
