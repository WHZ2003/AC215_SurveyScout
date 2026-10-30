# Qwen dense+sparse retrieval experiments

The default remains the milestone2 BM25 + MiniLM + Chroma hybrid. Experiments are opt-in,
use separate files and caches, and do not rewrite `processed/index.json`, the Chroma
collection, the preserved v1 release, or the source SQLite corpus. The review harness
continues to use its existing default; this addition exposes experimental retrieval
through `search_papers`, `/api/v1/search`, and a separate evaluation CLI.

The initial implementation was tested with synthetic local data and fake embedding
responses. A separately authorized live Qwen pilot is described below. The exact backend
is a correctness reference, not a production ANN replacement.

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

Completed on 2026-10-29: 1,024 papers, 3,232 chunks, five training queries, Qwen v4 at
1024 dimensions. The bundle passed checksum validation and an offline MCP retrieval
check with network requests forbidden. [Recorded results](evidence/qwen_pilot_20261029.json):

| Controlled profile | Recall@20 | nDCG@20 | Recall@100 |
|---|---:|---:|---:|
| H1: BM25 + MiniLM | 0.08329 | 0.26753 | 0.32310 |
| H4: Qwen dense + sparse | 0.08578 | 0.26830 | 0.35819 |
| S2: MiniLM only | 0.10473 | 0.32693 | 0.40017 |
| S4: Qwen dense only | 0.07389 | 0.28686 | 0.43163 |

H4-H1 Recall@20 improved by 0.249 percentage points, with paired bootstrap 95% CI
[-1.017, +1.765] percentage points. This does not show a clear improvement. MiniLM alone
had the highest Recall@20 in this pilot; the default baseline remains unchanged.
Saved successful responses reported 247,809 tokens across 326 requests, including the
smoke check. One incomplete HTTP response interrupted generation; a bounded retry fix
and the existing cache allowed recovery. That interrupted response may have unobserved
billable usage, so the saved token total is not a complete billing statement.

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
The following commands describe the workflow; they were not run on the real corpus in
this change. Choose a new output directory for each frozen version.

```powershell
uv run --project src/data-processor python -m processor.experiment prepare --corpus data/interim/corpus.sqlite --dataset data/processed/v1 --output data/experiments/inputs-v1

uv run --project src/data-processor python -m processor.experiment encode --prepared data/experiments/inputs-v1 --output data/experiments/qwen-v4-v1 --cache data/experiments/embedding-cache

uv run --project src/data-processor python -m processor.experiment encode-queries --bundle data/experiments/qwen-v4-v1 --dataset data/processed/v1 --split train --cache data/experiments/embedding-cache

uv run --project src/data-processor python -m processor.experiment evaluate --bundle data/experiments/qwen-v4-v1 --dataset data/processed/v1 --split train --cache data/experiments/embedding-cache --output outputs/retrieval/train-v1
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

## Local Cross-Encoder pilot (2026-10-29)

The local reranking experiment preserves every original baseline and reads only the frozen
five-query pilot. It makes no embedding or paid API requests. Model preparation downloads public
weights separately; the evaluator loads local files and blocks Python network connections,
regardless of ambient API credentials. It does not load `.env`.

The fixed model is
[`cross-encoder/ms-marco-MiniLM-L6-v2`](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2/tree/233902d25c440f23af6f7d6e94d2946bac0bee0a),
revision `233902d25c440f23af6f7d6e94d2946bac0bee0a`. Its original FP32 ONNX file has SHA-256
`5d3e70fd0c9ff14b9b5169a51e957b7a9c74897afd0a35ce4bd318150c1d4d4a`.
The public model-card example was reproduced locally before evaluating the pilot.

The prepared local folder `.local/models/ms-marco-MiniLM-L6-v2` contains the tokenizer,
configuration, ONNX weights and `model-manifest.json` with their checksums. Weights are ignored
by Git. The model manifest and all source artifacts are validated before inference.
To reproduce using this prepared folder, run from the repository root with a fresh output path:

```powershell
$env:PYTHONPATH = "src/data-processor"
.\src\data-processor\.venv\Scripts\python.exe -m processor.rerank --pilot data/experiments/qwen-pilot-v1 --model .local/models/ms-marco-MiniLM-L6-v2 --output outputs/rerank-reproduction
```

The protocol is fixed before scoring, with no parameter fitting or model selection on gold:

- **R1**: rerank the existing MiniLM Top100.
- **R2**: rerank the deduplicated union of MiniLM Top100 and Qwen dense Top100.
- **U0**: use that same union with equal RRF, constant 60, without Cross-Encoder reranking.

R1 and R2 reuse identical query-paper scores for shared candidates. Only the query and
`title + two newlines + abstract` enter the model. The input limit is 512 tokens. Documents
that exceed it retain all tokens through overlapping document windows, repeat the complete
query in each window, and use the maximum window logit. The pilot contains one such long pair.
No title, abstract, candidate rank or date is obtained from evaluation gold.

The completed run is in `data/experiments/qwen-pilot-v1/rerank-minilm-l6-v2`. It scored 606 unique
query-paper pairs across 607 windows on CPU. The initial attempt completed scoring but stopped
at an overly strict floating-point equality check while aggregating preserved baselines.
After correcting only that check, the identical model and protocol were rerun; no model or
ranking settings were changed based on performance. The interrupted artifacts remain in the
separate `.building` directory for audit.

| Profile | Recall@20 | nDCG@20 | Total gold hits across five Top20 lists |
| --- | ---: | ---: | ---: |
| S2: original MiniLM | 10.47% | 0.3269 | 33 |
| H1: original controlled BM25 + MiniLM | 8.33% | 0.2675 | 27 |
| H4: original Qwen dense + sparse | 8.58% | 0.2683 | 28 |
| U0: MiniLM + Qwen dense RRF | 7.68% | 0.2926 | 26 |
| R1: MiniLM candidates reranked | 6.04% | 0.1960 | 18 |
| R2: union candidates reranked | 6.50% | 0.2047 | 19 |

Both reranked configurations lose gold hits on all five questions relative to S2. R2 improves
on R1 only for the neuro-symbolic question (three hits instead of two); the other four hit
counts are unchanged. The mathematical reasoning question falls from four gold hits to zero.
The R2-minus-S2 paired bootstrap Recall@20 difference is -3.98 percentage points, with a
95% interval of [-5.33, -2.55] on these five queries. This is exploratory training-pilot
evidence, not a held-out generalization claim. This configuration should not replace the baseline.

The generic MS MARCO passage-ranking task differs from recovering a broad survey's references.
Several high-ranked papers are topically plausible but uncited; without human judgments it is
not possible to separate actual relevance errors from incomplete citation labels. Also, these
rerankers read title/abstract text rather than the baseline's maximum-scoring 600-character
chunk. This experiment evaluates that complete reranking configuration, not model architecture
alone. Adding candidates cannot compensate for a scorer that ranks existing gold lower.

The [tracked evidence](evidence/local_rerank_20261029.json) contains the model contract,
per-query counts, comparisons and integrity checks. The full run saves `protocol.json`,
`scores.jsonl`, `rankings.jsonl`, `per-query.jsonl` and `report.json`. Independent calculations
reproduced the metrics and ordering; one pair per query was rescored individually and matched
its batched score exactly. Original results and the default production retrieval path remain
unchanged. Processor tests cover overflow preservation, immutable outputs, candidate membership,
network denial, source checksum/date validation and shared-score comparisons.

## Abstract relevance audit after reranking (2026-10-29)

The follow-up audit provides stronger evidence of a mismatch between citation labels and
query relevance than of a general relevance collapse in the head rankings. This revises the
earlier tentative explanation that the MS MARCO model/task mismatch was the main suspect.
Citation Recall@20 still genuinely decreased; the audit examines whether that decrease also
means less relevant papers for a reader. It does not change the frozen gold or deploy a new model.

The assessment used local titles and complete abstracts, with no network or paid API calls.
The sample was fixed before judging: the union of all three methods' Top5 for five queries
(44 distinct query-paper pairs), plus two displaced gold papers and two non-gold new Top20
arrivals per query where available. Overlap between these strata gives 62 distinct pairs.
The diagnostic extras were selected by rank, not randomly, and must not be used to estimate
the relevance of all Top20 results.

The assessor was the Codex assistant, not a human expert or independent judging model. The
judging packet omitted ranks, method names, paper IDs and gold labels; the 62 decisions and
supporting abstract quotations were frozen before joining the answer key. Some titles had
already appeared in the conversation, so this is not a perfectly blind or independent study.

Grades were fixed in advance: 2 = directly addresses at least one core query subtopic;
1 = related background, neighbouring task or a limited relevant component; 0 = no substantive
connection. A paper need not answer every facet of a broad query to earn grade 2. The audit
assesses relevance from abstracts, not research validity, citation completeness or full-text
quality. Some boundary decisions are explicitly marked medium confidence in the evidence.

| Method | Citation-labelled entries in Top5 | Directly relevant entries by abstract review |
| --- | ---: | ---: |
| Original MiniLM | 9/25 (36%) | 17/25 (68%) |
| MiniLM candidates reranked | 6/25 (24%) | 20/25 (80%) |
| MiniLM + Qwen dense candidates reranked | 6/25 (24%) | 20/25 (80%) |

The two reranked Top5 lists are identical for every question; their equal results are not
independent replications. Of the 19 non-gold entries in the reranked Top5, 14 were judged
directly relevant and five partially relevant. The corresponding figures for original MiniLM
are nine directly relevant and seven partially relevant among 16 non-gold entries.

| Query topic | Original MiniLM directly relevant / 5 | Reranked directly relevant / 5 |
| --- | ---: | ---: |
| Neuro-symbolic NLP | 1 | 3 |
| Seq2seq knowledge graph construction | 2 | 3 |
| Dialect NLP | 5 | 5 |
| Legal NLP | 5 | 4 |
| Mathematical reasoning and formal proof | 4 | 5 |

Examples of relevant papers receiving no citation credit:

- **P012, 2203.04857**, *Neuro-symbolic Natural Logic with Introspective Revision for Natural
  Language Inference*: MiniLM rank 19 to reranked rank 1. The abstract directly describes
  natural-language inference, interpretable reasoning paths and systematic generalization.
- **P035, 2305.14976**, *GPTAraEval*: rank 19 to 3. Despite its broad title, the abstract
  explicitly compares Modern Standard Arabic and Dialectal Arabic and documents dialect
  performance shortcomings.
- **P042, 2604.03789**, *Automated Conjecture Resolution with Formal Verification*: rank 55 to
  3. The abstract describes informal mathematical reasoning, Lean formalization and verified
  conjecture resolution. All five reranked head papers for the mathematical question were
  judged directly relevant, although none is gold.

Examples of actual prioritization problems:

- **P056, 1910.08435**, *Using Local Knowledge Graph Construction to Scale Seq2Seq Models to
  Multi-Document Inputs*: rank 21 to 5. This builds a graph as **input** to a seq2seq QA or
  summarization model; it does not use seq2seq to construct a graph as the requested output.
- **P041, 2501.12826**, *Open or Closed LLM for Lesser-Resourced Languages? Lessons from Greek*:
  rank 43 to 1 for legal NLP. It includes a relevant legal-text clustering case study, but most
  of the paper concerns general Greek NLP. It is partially relevant, not unrelated.
- **P021, 2110.00976**, *LexGLUE*: rank 10 to 32. This directly relevant legal NLP benchmark is
  pushed out of Top20. Similar demotions show that citation loss cannot all be dismissed as
  a label problem.

Among the ten sampled displaced gold papers, seven are directly relevant and three are
background/adjacent. Among ten sampled non-gold new Top20 arrivals, five are directly relevant
and five adjacent. These samples are not matched replacements or representative estimates,
but they demonstrate that both useful promotions and harmful demotions occur below the head.

All five local Semantic Scholar reference snapshots were checked against their hashes in the
frozen release. None of the 44 sampled non-gold entries matched a stored reference by arXiv ID
or normalized exact title; the exploratory fuzzy-title check also found no match above 0.88.
Thus this sample provides no evidence that an already-collected citation was simply lost by
ID mapping. It supports incomplete **relevance coverage** of citation labels, which differs
from an extraction bug. The unversioned reference graph does not prove absence from the actual
survey bibliography; full-text citation verification was not performed.

The defensible conclusion is limited to these reviewed samples: the head rankings do not show
the relevance degradation suggested by citation metrics, and label/target mismatch is a more
prominent explanation there. Real model ranking errors remain. This audit cannot quantify what
fraction of the entire Recall@20 decrease comes from each cause, or establish held-out gains.
Keep citation recovery as one task and assess query relevance separately with independently
reviewed labels before selecting a production reranker.

The [complete evidence](evidence/relevance_audit_20261029.json) contains all 62 judgments,
confidence levels, abstract quotations, ranks, gold membership, query summaries and reference
checks. Local audit files are under `data/experiments/qwen-pilot-v1/relevance-audit-v1`:
`protocol.json`, `blind.jsonl`, `key.jsonl`, `judgments.jsonl`, `judgments-lock.json`,
`joined.jsonl`, `reference_matches.json` and `summary.json`.

## Qwen dense+sparse abstract relevance audit (2026-10-29)

The original H4 Qwen dense+sparse results show two different problems: citation labels miss
many relevant results for dialect, legal and mathematical questions, while neuro-symbolic NLP
and seq2seq knowledge-graph construction show substantial task-scope errors. The findings do
not support treating every non-gold result as irrelevant, or attributing every low score to
incomplete labels. This audit uses cached original rankings, without Cross-Encoder reranking,
new embeddings, network access or paid API calls. Production retrieval and frozen gold are unchanged.

The fixed sample covers **all H4 Top20 for all five training questions** (100 result slots),
plus all S2/H1/S3/S4 Top5 and up to two dense Top20 gold papers displaced by fusion per query.
After deduplication there are 125 query-paper pairs. Forty-six prior judgments were reused
unchanged; 79 new full abstracts were read with rank, method, paper ID and gold hidden. New
judgments were frozen before opening the key. This is the same Codex assistant's assessment,
not an independent model, human expert panel or perfectly blind study. The earlier rubric
remains: 2 directly addresses at least one query subtopic, 1 related background/adjacent task,
0 off target. Exact abstract quotations support every grade. Direct relevance does not imply
research validity, complete facet coverage, nonredundancy or answer usefulness.

| Query topic | Gold hits in H4 Top20 | Directly relevant | Background/adjacent | Off target | Directly relevant among non-gold |
| --- | ---: | ---: | ---: | ---: | ---: |
| Neuro-symbolic NLP | 3 | 6 | 13 | 1 | 6/17 |
| Seq2seq knowledge graph construction | 6 | 3 | 16 | 1 | 0/14 |
| Dialect NLP | 10 | 19 | 1 | 0 | 9/10 |
| Legal NLP | 5 | 20 | 0 | 0 | 15/15 |
| Mathematical reasoning and formal proof | 4 | 18 | 2 | 0 | 14/16 |
| Total | 28/100 | 66/100 | 32/100 | 2/100 | 44/72 |

Of 72 non-gold entries, 44 (61.1%) directly address the query, 26 are partially relevant and
two are off target under this rubric. Two directly relevant H4 entries have medium confidence;
downgrading both would reduce direct relevance from 66 to 64 of 100, without changing the
qualitative conclusion. These are assessed precision counts, **not corrected Recall@20**.
The full denominator of relevant papers is unknown. Original macro citation Recall@20 remains
8.58%; 28/100 is a head hit fraction, not that recall. Controls have complete judgments only at
Top5, so this audit cannot compare their full Top20 relevance with H4.

| Method | Gold hits in pooled Top5 | Directly relevant in pooled Top5 |
| --- | ---: | ---: |
| S2 MiniLM | 9/25 | 17/25 |
| H1 BM25 + MiniLM | 7/25 | 14/25 |
| S3 Qwen sparse | 8/25 | 14/25 |
| S4 Qwen dense | 6/25 | 18/25 |
| H4 Qwen dense+sparse | 5/25 | 16/25 |

On the KG question, S4 has two directly relevant Top5 papers, S3 none, and H4 none. The
neuro-symbolic NLP query also brings back general neural-symbolic reasoning, vision and solver
papers that do not directly address NLP. Similar weaknesses affect other methods; this is not
evidence that Qwen is uniquely unsuitable. Sparse retrieval and equal-weight rank fusion can
amplify task ambiguity, even when dense retrieval already found a useful paper.

Concrete examples of relevance without gold credit:

- **D066, 2203.05843**, *An Interpretable Neuro-Symbolic Reasoning Framework for Task-Oriented
  Dialogue Generation*: H4 rank 1, grade 2, non-gold. Dialogue generation and interpretable
  reasoning directly address the NLP query.
- **D009, 2410.09527**, *LexSumm and LexT5*: H4 rank 2, grade 2, non-gold. Legal summarization
  datasets and modeling directly address the legal query.
- **D115, 2605.13171**, *Formal Conjectures*: H4 rank 2, grade 2, non-gold. Mathematical
  statements in Lean 4 and a verified-discovery benchmark directly address the math query.

Concrete scope and fusion failures:

- **D082, 2010.01480**, *Knowledge-Enhanced Personalized Review Generation with Capsule Graph
  Neural Network*: H4 rank 3, grade 1. It uses a graph to generate review text; the query asks
  about using seq2seq to construct a graph. Sharing topic words does not preserve task direction.
- **D069, 2104.08273**, *Membership Inference Attacks on Knowledge Graphs*: S4 rank 44,
  S3 rank 2, H4 rank 12, grade 0. Privacy attacks are not the requested generative construction.
- **D102, 2109.06133**, *Neuro-Symbolic AI: An Emerging Class of AI Workloads and their
  Characterization*: H4 rank 13, grade 0. Hardware/workload characterization does not directly
  address the query's NLP capabilities.
- **D122, 2209.07299**, *Knowledge Is Flat*: S4 rank 3, absent from S3 Top100, H4 rank 59,
  grade 2 and gold. This explicitly studies seq2seq KG completion; fusion demonstrably loses
  a relevant head result. **D008, 2205.12615**, *Autoformalization with Large Language Models*,
  similarly falls from dense rank 6 to hybrid rank 53. Seven of eight sampled displaced dense
  gold papers are directly relevant; the eighth concerns adjacent semantic parsing. These
  diagnostic samples do not estimate the frequency of harmful demotions across all queries.

### One stored citation omitted from gold

All five cached Semantic Scholar reference snapshots still match the frozen release hashes.
The title/ID check now finds one match among the audited non-gold entries: **D016, 2505.23754,
DeepTheorem**, H4 rank 11 and S3 rank 5 for the mathematical question. The raw reference contains
the title with typographic quotation marks and `Ad-vancing`; `arxiv_id`, `s2_id` and `year` are
null. Removing punctuation yields the same title as the corpus paper, but its ID is absent from
the frozen gold. This is direct evidence of a stored citation/gold omission, in addition to
the broader mismatch between citations and query relevance. It was not among the previous
audit's 44 non-gold entries, so the previous no-match finding remains accurate for that sample.

This check did not inspect the original resolver implementation or the survey PDF bibliography.
It cannot establish an overall omission rate, or prove that the other 71 H4 non-gold results
were absent from the actual bibliography. No citation or grade was silently amended. A follow-up
should review the missing-ID/title linkage separately and retain the original citation benchmark
alongside independently reviewed relevance judgments.

The five questions are training queries in a gold-inclusive pilot pool; the counts are descriptive,
not held-out model-selection evidence. The next useful offline comparisons should distinguish
task direction and domain constraints on the KG/NLP questions and evaluate fusion on relevance
labels separately from citation recovery. The existing baseline should remain in place.

The [complete evidence](evidence/dense_sparse_relevance_audit_20261029.json) includes all 125
grades, exact supporting abstract quotations, ranks, source hashes, reference matches and per-query
counts. Local files are in `data/experiments/qwen-pilot-v1/dense-sparse-relevance-audit-v1`:
`protocol.json`, `blind-new.jsonl`, `key.jsonl`, `reused-judgments.jsonl`, `new-judgments.jsonl`,
`judgments-lock.json`, `joined.jsonl` and `summary.json`. Offline checks validate source hashes,
all 125 evidence substrings, unchanged prior grades, complete head rank coverage, and reproduction
of original gold hit counts. No production source files or benchmark labels were modified.

## Citation mapping repair and fixed-ranking rescore (2026-10-29)

Repairing verified citation-to-ID omissions does **not** overturn the main pilot conclusion:
MiniLM remains best at citation Recall@20, and both Cross-Encoder configurations remain below
it. One small comparison changes direction: H4 Qwen dense+sparse was slightly above H1
BM25+MiniLM before repair and is slightly below it afterward. These differences are descriptive
results on five training questions, not evidence of statistical significance or generalization.

### Root cause and conservative repair

The original `surveyscout/dataset.py` was recovered from the local pre-migration backup. Its
SHA256 exactly matches `data/processed/v1/manifest.json`'s recorded source hash. In
`eligible_surveys`, a reference without `arxiv_id` is immediately counted as `no_arxiv_id`
and skipped; invalid IDs are also skipped. There is no title fallback. This confirms the
cause of the DeepTheorem omission identified above.

The new `processor.gold_repair` command produces a separate, versioned **evaluation overlay**.
It first reproduces the original ID-only gold for all 100 frozen surveys, then resolves missing
or invalid IDs using full titles in the entire 275,496-paper corpus. Automatic additions require:

- A unique exact title after Unicode NFKC normalization, case folding, and removal of spacing
  and punctuation. This handles typographic quotes, ligatures and `Ad-vancing` extraction errors.
- At least 30 normalized characters and five tokens in the matched corpus title. Counting
  corpus-title tokens also accommodates reference extraction that removed all spaces.
- A publication-year difference of at most one when a reference year is supplied.
- The unchanged strict publication/update cutoff and benchmark-survey exclusions.

Valid explicit IDs are never replaced with a title guess. Duplicate normalized titles, short
titles and year conflicts are not automatically accepted. There is no fuzzy matching, semantic
judging, model inference or paid API use. Python network connections are blocked during the run.
The backup builder, raw references, corpus, source release, training pairs, splits, production
configuration and original ranking files remain unchanged. This overlay must not be presented
as a regenerated training release: its training-pair labels have deliberately not been rewritten.

Across 17,976 reference records, gold increases from **6,965 to 7,132 query-paper pairs**:
167 additions across 76 of 100 surveys. Sixteen short-title matches and seven year-conflict
matches remain for review; 6,901 unmatched-title records are unresolved, not confirmed omissions.
Another 3,195 explicit IDs point outside the source corpus, and 720 resolved records fail the
existing time/survey eligibility rules. These are not silently added. Five duplicate reference
records explain why the `already_gold` record count exceeds the original unique gold count.

### Fixed pool, full gold and conditional gold

Only the existing five-question pilot has cached retrieval/reranking outputs. No new candidates,
embeddings or model scores were generated, and the 1,024-paper pool was not enlarged. The repair
adds nine query-paper labels for these questions, but only four are inside that pool:

| Question | Original gold | Corrected full gold | Added within pool | Added outside pool |
| --- | ---: | ---: | ---: | ---: |
| Neuro-symbolic NLP | 44 | 46 | 2 | 0 |
| Seq2seq KG construction | 67 | 70 | 1 | 2 |
| Dialect NLP | 59 | 59 | 0 | 0 |
| Legal NLP | 68 | 68 | 0 | 0 |
| Mathematical reasoning | 142 | 146 | 1 | 3 |
| Total | 380 | 389 | 4 | 5 |

The four in-pool additions are three distinct papers: `1910.02339` for the NLP question,
`2010.05446` for both NLP and KG, and DeepTheorem `2505.23754` for mathematics. The five
out-of-pool additions are `1909.03227`, `2008.09249`, `2402.14740`, `2501.12948` and
`2502.14739`. All nine have stored citation evidence and pass the unchanged eligibility rules.

The **corrected full** view retains all 389 labels in the recall denominator, including the five
papers unavailable to this fixed pool. The **corrected in-pool** view uses 384 labels and is a
conditional diagnostic, not full-corpus recall. Reporting both avoids either hiding missing
candidates or attributing their absence to a change in ranking quality. The original view is
recomputed and checked against the saved original metrics. A0 retains its separate ranking
at each k; it is not incorrectly reconstructed by truncating its Top100 list.

| Method | Original R@20 | Corrected full R@20 | Corrected in-pool R@20 | Original nDCG@20 | Corrected nDCG@20 |
| --- | ---: | ---: | ---: | ---: | ---: |
| A0 original-style exact reference | 7.61% | 7.61% | 7.65% | 0.2430 | 0.2519 |
| S1 BM25 | 5.48% | 5.96% | 6.00% | 0.1753 | 0.1961 |
| S2 MiniLM | **10.47%** | **10.68%** | **10.77%** | **0.3269** | **0.3340** |
| S3 Qwen sparse | 7.56% | 7.83% | 7.89% | 0.2791 | 0.2972 |
| S4 Qwen dense | 7.39% | 7.68% | 7.75% | 0.2869 | 0.2933 |
| H1 BM25 + MiniLM | 8.33% | 8.75% | 8.81% | 0.2675 | 0.2828 |
| H2 BM25 + Qwen dense | 7.00% | 7.43% | 7.50% | 0.2072 | 0.2251 |
| H3 Qwen sparse + MiniLM | 9.07% | 9.02% | 9.09% | 0.3059 | 0.3145 |
| H4 Qwen dense + sparse | 8.58% | 8.56% | 8.63% | 0.2683 | 0.2762 |
| U0 MiniLM + dense candidate RRF | 7.68% | 7.54% | 7.61% | 0.2926 | 0.2926 |
| R1 MiniLM candidates reranked | 6.04% | 6.37% | 6.41% | 0.1960 | 0.2025 |
| R2 MiniLM + dense union reranked | 6.50% | 6.37% | 6.41% | 0.2047 | 0.2047 |

The two corrected nDCG@20 views coincide because every gold count remains above 20. All
Recall/nDCG/zero-hit metrics at 10, 20, 50 and 100 are available in the evidence. Qwen dense
still has the highest corrected full Recall@100 (43.15%, versus MiniLM's 40.50%); that does not
make it best at Recall@20.

H4 gains the DeepTheorem hit (total Top20 gold hits 28 to 29), but its macro Recall@20 slightly
decreases because the gold denominators also grow. H1 gains two hits (27 to 29), and MiniLM
gains one (33 to 34). H4-minus-H1 moves from +0.25 to -0.19 percentage points using full gold;
the direction also reverses in the in-pool view. R1 gains one NLP hit and now ties R2 on
Recall@20; both still have zero gold hits in the mathematical question's Top20. These are
annotation changes applied to identical rankings, not retrieval improvements or regressions.

The mapping omissions are real, but their repair is too small to explain the large difference
between topical relevance and citation recall observed in the abstract audit. Citation recovery
and query relevance remain different evaluation targets, and real scope/fusion errors remain.

### Artifacts and validation

The canonical output is `data/experiments/qwen-pilot-v1/gold-repair-v2/`:

- `original/{train,val,test}/gold.jsonl`: byte-identical copies of the source gold.
- `corrected/{train,val,test}/gold.jsonl`: additive corrected gold for the frozen 100 surveys.
- `pilot-{original,corrected_full,corrected_in_pool}-gold.jsonl`: the three pilot label views.
- `mapping-audit.jsonl`, `changes.jsonl`, `pilot-per-query.jsonl`, `report.json`: source-level
  evidence, exclusions, additions, counts, all aggregate metrics and checksums.

The preliminary `gold-repair-v1` output is retained; it counted words in raw extracted titles.
Version 2 counts words in corpus titles, recovering additional space-stripped references. Its
five-question additions and metrics are identical to v1. Neither output overwrites source gold.

From the repository root in PowerShell, with a fresh output directory:

```powershell
$env:PYTHONPATH = (Resolve-Path src/data-processor).Path
.\src\data-processor\.venv\Scripts\python.exe -m processor.gold_repair `
  --pilot data/experiments/qwen-pilot-v1 --release data/processed/v1 `
  --corpus data/interim/corpus.sqlite --references data/raw/references `
  --output data/experiments/qwen-pilot-v1/gold-repair-new
```

Fourteen targeted tests pass with 89.16% module coverage. They cover Unicode/hyphenation/spacing,
ID normalization, ambiguous/short/conflicting matches, exact cutoff boundaries, survey exclusion,
deduplication, old-gold reproduction, k-specific rankings, denominator changes, immutable outputs,
network denial and rejection of changed sources. Ruff passes. An independent formula-based
calculation reproduces all three views; raw-reference hashes and original gold bytes are unchanged.
The [tracked evidence](evidence/gold_mapping_repair_20261029.json) includes all additions, source
fingerprints, exact metrics, validation results and the original builder identity.

## Planned offline Recall@20 improvements after gold repair

Status: recorded before implementation; Stage 0/1 results are documented below. Stage 2/3
have not run. The production BM25+MiniLM default stays in place. Use `gold-repair-v2` as the
primary citation evaluation overlay, and retain original gold as a sensitivity control.

### Why start with ranking and task scope

The cached results give the following corrected-full-gold counts:

| Target question | Gold count | MiniLM hits@20 | MiniLM hits@100 | MiniLM+dense Top100 union | Gold in that union |
| --- | ---: | ---: | ---: | ---: | ---: |
| Neuro-symbolic NLP | 46 | 6 (13.04%) | 26 | 117 papers | 29 |
| Seq2seq KG construction | 70 | 9 (12.86%) | 22 | 132 papers | 30 |

Adding sparse Top100 increases these unions to 131/155 candidates and 31/32 gold papers,
respectively: only two extra gold per question. This does not establish that expansion is
useless, but makes ranking and task scope the first hypotheses to test. Even MiniLM's original
Top100 contains more than 20 gold papers for each question. A candidate oracle is a diagnostic
upper bound, never a scoring feature or achievable performance prediction.

The abstract audit found H4 direct relevance of only 6/20 and 3/20 for these topics. It exposed
graph-to-text versus text-to-graph confusion, use of an existing KG versus construction/completion,
and general neuro-symbolic vision/hardware work versus NLP. Some citation gold is itself useful
background rather than a direct answer, so blanket topic filtering could improve precision while
hurting citation recall. Use small, explainable score adjustments instead of hard exclusions.

### Stage 0: freeze comparisons and complete the baseline assessment

- Freeze query text, corrected gold, corpus pool, original date/exclusion rules, candidate IDs,
  source hashes, scoring policy and the following small experiment matrix before running it.
- Reuse S2, H1, S4, H4, U0 and original-query R1/R2 results. S2 is the strongest experimental
  Recall@20 control; H1 remains the production-default control. Do not select a weaker control
  merely to claim improvement.
- Complete the missing MiniLM Top20 abstract assessments: seven NLP and eight KG entries.
  Reuse existing judgments unchanged. For every later method, blind-review newly appearing
  Top20 papers with method/rank/gold hidden and the same 0/1/2 rubric. Prefer a second reviewer
  for disputed cases; assistant-only assessment must be identified as such.
- Do not train on these relevance judgments or use paper IDs, exact paper-title whitelists,
  citation membership or reference-list text as ranking features.

### Stage 1: fixed candidates, controlled fusion and task adjustment

Run a six-cell matrix on each target question: two candidate sets times three adjustment levels.
Candidate sets are C1 = original MiniLM Top100 and C2 = union of original MiniLM Top100 and
Qwen dense Top100. Preserve complete C2 sets (117 and 132), rather than silently truncating
them to 100 before ranking. This is a candidate-budget difference and must be reported.

Use the **same** prior in every cell, calculated from the original route ranks before candidate
restriction, so the candidate-set ablation does not also change the scoring function:

```text
b(d) = 61 * [0.7 / (60 + rank_MiniLM(d)) + 0.3 / (60 + rank_QwenDense(d))]
score(d) = b(d) + lambda * task_match(d)
lambda in {0, 0.10, 0.20}
```

A route absent from its original Top100 contributes zero; weights are not renormalized per
document. Tie-break by paper ID. These are predeclared heuristic settings, not demonstrated
optima. Do not perform a broad fusion-weight search on two questions. Lambda=0 supplies the
matched control for each pool; existing S2 and U0 remain external controls. Qwen sparse is not
part of this first-stage score because the audit already shows concrete sparse-driven scope
errors. It returns as an explicit candidate-source ablation in Stage 3.

`task_match` is a deterministic, inspectable title/abstract heuristic with values +1, 0 or -1.
Log the matched task expressions and supporting sentences. Positive evidence takes precedence
for genuinely mixed-task papers; uncertain/background cases receive 0. A negative adjustment
requires evidence that the primary task is outside scope, not merely presence of a word such
as `vision`, `QA` or `graph`. Freeze the templates before evaluating metric changes.

| Question | Positive task evidence | Negative task evidence | Keep neutral |
| --- | --- | --- | --- |
| KG | Seq2seq/generative extraction of triples, entities/relations; generation of missing KG facts; graph-output structure/linearization | Graph used as input to generate prose/reviews; query-only QA over a fixed KG with no construction component; membership/privacy attack | General KG representation, NER background, ambiguous multi-task methods |
| Neuro-symbolic NLP | Language inference, language understanding, semantic parsing, dialogue or textual QA combined with symbolic/logical/program reasoning | Vision-only non-language tasks; SAT-only solver work; hardware/workload characterization without NLP capabilities | General reasoning foundations, or abstracts insufficient to decide |

VQA is not automatically penalized: an explicit natural-language reasoning contribution may
qualify. Likewise a paper combining KG completion and QA is not rejected for mentioning QA.
The hypothesis is that modest task evidence will recover useful rankings without removing
foundational references. It may fail; report both citation and relevance effects.

### Stage 2: test whether concrete subqueries help the existing local reranker

Use the fixed C2 candidate set for both arms. Keep the installed ONNX MS MARCO MiniLM model,
document windows, max-window aggregation and all other settings identical. Compare the original
broad question against three concrete subqueries, written from the question only:

| Topic | Frozen subqueries |
| --- | --- |
| KG | `Sequence-to-sequence joint entity and relation extraction generating triples from text`; `Generative knowledge graph completion predicting missing entities relations or triples`; `Sequence generation targets and structural constraints for knowledge graph construction` |
| NLP | `Neuro-symbolic natural language inference with interpretable logical reasoning`; `Neural symbolic language understanding question answering and dialogue reasoning`; `Neuro-symbolic semantic parsing compositional generalization and learning from limited language data` |

For each subquery, rank C2 by its local score and convert ranks to [0,1] percentiles; aggregate
by the maximum percentile across the three facets. This asks whether a paper addresses at least
one facet without treating raw logits from different queries as calibrated probabilities. The
original-query arm also receives percentile normalization. In both arms use the fixed blend
`0.7 * b(d) + 0.3 * reranker_percentile(d)`, without the Stage 1 task adjustment, to isolate
the subquery intervention. Existing pure R1/R2 remain separate controls. Do not automatically
combine every successful component; any later combination is a new exploratory configuration.

Reuse original-query scores where complete and valid. Three facets times the 249 C2 query-paper
pairs require 747 new local pair evaluations; count and report overflow windows separately.
No model download, Qwen call or fine-tuning is required. Cache local scores by model, text and
query hashes. The weak original MS MARCO result is why this is a controlled secondary experiment,
not a presumed improvement.

### Stage 3: conditional candidate expansion, one change at a time

Only after Stages 1/2 establish the ranking behavior, test the same frozen scorer with:

1. Addition of original Qwen sparse Top100 candidates: measure whether the two extra available
   gold per question survive to Top20. Do not simultaneously give the sparse rank a new fusion
   weight, which would confound candidate expansion with scoring.
2. Route depth 100 to 200, using the already stored raw routes. Avoid a broad depth sweep.
3. If useful candidates are still absent, run the above subqueries through **local MiniLM and
   BM25** over the same 1,024-paper pool. Qwen keeps its original-query cache; new Qwen query
   embeddings are not available without generation and must not be silently requested.

Report gold coverage before reranking, final hits@20 and the ratio of candidate gold surviving
to Top20. Scorers requiring additional local features/scores must compute them symmetrically
for new candidates, never assign missing values as if they were measured. Keep these comparisons
separate from the fixed-candidate matrix. Do not expand the corpus or mix in uncached full-corpus
results in this round.

For depth or subquery expansion, first freeze a shared feature table for both the smaller-pool
control and expanded pool. Recompute the control with that same table and unchanged formula
parameters. In particular, do not leave new candidates with both rank-prior terms zero solely
because Stage 1 used depth 100, or give only the expanded arm access to richer rank features.
This matched control separates the effect of more candidates from the effect of more scoring
information. Any subquery-generated candidates must be date/exclusion filtered before ranking.

### Measurements, decision rules and deliverables

For every arm report per-question and five-question macro Recall@20/nDCG@20 on corrected full
gold, corrected in-pool gold, and original gold; hit counts; candidate coverage; directly relevant
Top20 fraction; off-target count; gained/lost gold papers; candidate count and local CPU cost.
Full-corpus relevance Recall@20 remains unavailable. Use the other three cached questions as
regression checks after fixing the target-task settings, not as extra tuning opportunities.
Task adjustments apply by query meaning, never survey ID. No production default changes follow
automatically from this small training-pilot experiment.

A useful exploratory target is at least two additional Top20 gold hits on each target question:
NLP 6 to 8 (13.04% to 17.39% full-gold recall), KG 9 to 11 (12.86% to 15.71%). This is a
target, not an expected result. A configuration is promising if it improves at least one target
without reducing the other's hits, does not lower assessed direct relevance or increase clearly
off-target results, and has no Recall@20 regression on the other three questions. Improvements
only in citation recovery or only in relevance must be named as tradeoffs rather than conflated.

Record all tested cells, including failures, with immutable `protocol.json`, candidate lists,
scores/features, rankings, metric reports and blinded review packets. Two target queries are
development cases; they cannot establish generalization or a reliable significance claim.
The first implementation batch should stop after **Stage 0 and Stage 1**, inspect the concrete
rank changes, and proceed to local reranking/expansion only if their hypotheses remain useful.

## Stage 1 execution: task-scope adjustments (2026-10-29)

The six predeclared cells are complete. The stronger scope adjustment improves the KG question
by one gold hit relative to MiniLM, and improves assessed direct relevance on both target
questions. It does not beat MiniLM's overall Recall@20: the neural-symbolic NLP question loses
two gold hits, and the dialect regression check loses one. None of the cells passes the full
acceptance gate. Production remains unchanged. No paid API, model inference, new embeddings,
query expansion or Stage 2 reranking was performed.

### Baseline and result judgments

The previously identified 15 gaps in MiniLM Top20 contained one judgment already available in
the earlier reranking audit. It was reused unchanged; 14 new full abstracts were assessed and
locked before joining the key. Across both target MiniLM Top20 lists, 26 judgments were reused
and 14 added. Each query has **7 directly relevant and 13 background/adjacent results**, with
no off-target results under the fixed rubric.

After executing the fixed cells, the union of their Top20 results and S2/H1/S4/H4 Top20 controls
contained 79 distinct target query-paper pairs. Sixty judgments were reused, and 19 additional
abstracts were read with method/rank/gold/IDs hidden and frozen before new metric inspection.
Thus 33 new judgments were made in this batch. All exact supporting quotations and confidence
levels are retained. The assessor is the same Codex assistant, not an independent model or
human panel. Some paper titles were known from earlier work, so blinding is imperfect.

The relevance comparison is complete for the two target questions only. The other three
questions have citation regression measurements; no new full Top20 relevance assessment was
made for them. Existing judgments were not revised to agree with the task heuristic or gold.

### Six-cell comparison

C1 uses MiniLM Top100. C2 uses its union with Qwen dense Top100, retaining 117 NLP and 132 KG
candidates. Every cell uses the same frozen `0.7 MiniLM + 0.3 Qwen dense` rank prior and
`score = prior + lambda * task_match`, with lambda 0, 0.10 or 0.20. The task heuristic uses
query meaning and title/abstract expressions, never IDs, gold, citation lists or judgment grades.
Its rules and candidate lists were written into a hashed protocol before scoring. No rule or
weight was changed after reading the experimental metrics.

Counts below are Top20 gold hits and assessed directly relevant results. Citation recall uses
46 NLP gold and 70 KG gold from the corrected full overlay.

| Method | NLP gold / 20 | NLP directly relevant / 20 | KG gold / 20 | KG directly relevant / 20 | Five-query corrected Recall@20 |
| --- | ---: | ---: | ---: | ---: | ---: |
| S2 MiniLM | **6** | 7 | 9 | 7 | **10.68%** |
| H1 BM25 + MiniLM | 4 | 6 | 6 | 5 | 8.75% |
| H4 Qwen dense+sparse | 3 | 6 | 6 | 3 | 8.56% |
| C1, lambda 0 | 4 | 7 | 8 | 6 | 9.62% |
| C1, lambda 0.10 | 3 | 7 | 9 | 7 | 9.47% |
| C1, lambda 0.20 | 4 | **10** | **10** | **8** | 10.19% |
| C2, lambda 0 | 4 | 7 | 8 | 6 | 9.62% |
| C2, lambda 0.10 | 3 | 7 | 9 | 7 | 9.47% |
| C2, lambda 0.20 | 4 | **10** | **10** | **8** | 10.19% |

For lambda 0.20, NLP recall is **8.70%**, below MiniLM's 13.04%; KG recall is **14.29%**,
above MiniLM's 12.86%. The two-target macro falls from 12.95% to 11.49%, while direct relevance
increases from 14/40 (35%) to 18/40 (45%). All six target configurations have zero grade-0
results. Two of the ten NLP direct judgments have medium confidence; downgrading both leaves
8/20, compared with MiniLM's seven high-confidence direct results. KG's eight are high confidence.
These are abstract relevance assessments, not a new relevance-recall denominator.

The two pools have identical target Top20 lists at each lambda, not merely equal hit counts.
Five-query nDCG@20 rises from MiniLM's 0.3340 to 0.3674 at lambda 0.20, even though Recall@20
falls: rewarding rank positions and counting recovered citations are different objectives.
Using original gold or corrected in-pool gold does not reverse the overall Recall@20 outcome:

| Gold view | MiniLM | C1/C2 lambda 0.20 |
| --- | ---: | ---: |
| Original | 10.47% | 9.96% |
| Corrected full | 10.68% | 10.19% |
| Corrected in-pool | 10.77% | 10.28% |

### What changed, and why the acceptance gate fails

**The prior already loses citations before scope adjustment.** NLP drops from six MiniLM hits
to four at lambda 0; KG drops from nine to eight. NLP loses the directly relevant
`1910.02339`, *Mapping Natural-language Problems to Formal-language Solutions Using Structured
Neural Representations*, and the background survey `2105.05330`, *Neuro-Symbolic Artificial
Intelligence: Current Trends*. The former has a positive task feature but still does not recover
its Top20 position at lambda 0.20. Scope adjustment cannot be credited or blamed for changes
that the candidate prior already caused.

**KG scope adjustment has a concrete benefit.** Relative to its matched lambda-0 control,
lambda 0.20 raises gold hits from eight to ten and direct relevance from six to eight. It pushes
out graph-to-text, AMR-to-text, graph-to-sequence translation and review-generation papers.
It brings back `2204.01098`, *A sequence-to-sequence approach for document-level relation
extraction*, and promotes `2109.04901`, *Document-level Entity-based Extraction as Template
Generation*. Both were independently judged directly relevant and are gold. Compared with
MiniLM, this is a net gain of one hit, short of the predeclared two-hit target.

**NLP relevance improves, but the heuristic has false positives.** The stronger setting promotes
dialogue and VQA papers and a relevant neural/symbolic KG-reasoning survey. However, it also
boosts `2011.02415`, *A Neuro-Symbolic Method for Solving Differential and Functional Equations*,
because a sentence says the system **does not require** a language model over symbolic mathematics.
The expression matcher does not handle this negation/domain distinction. It also boosts
`2111.12038`, *Learning Symbolic Rules for Reasoning in Quasi-Natural Language*, although the
abstract does not establish a neural component. The assessor classified these as adjacent
work, not direct neural-symbolic NLP. These limitations are retained as findings; the rules
were not patched and rerun on the same observed outcomes.

**The candidate-union result is constrained by the formula.** A dense-only candidate has no
MiniLM Top100 contribution and a prior of at most 0.3. Even at lambda 0.20 its theoretical
maximum is 0.5. Actual best dense-only scores at that setting are 0.3605 for NLP and 0.3694 for
KG; the respective Top20 thresholds are 0.8058 and 0.7144. The extra candidates cannot enter
under this configuration. This does not establish that their content or candidate coverage is
unhelpful. It shows that this missing-route treatment and fixed prior suppress the intended
candidate-expansion intervention. A future comparison must give both control and expanded
sets the same complete scoring features before interpreting a null result.

**Non-target regression remains.** With neutral task adjustments, the same prior yields
11 dialect, four legal and five mathematical gold hits, versus MiniLM's 12, three and four.
Lambda cannot change these three questions because their task feature is zero. The dialect
loss violates the planned no-regression gate. Improvements over the weaker H1 production
reference do not establish improvement over the strongest S2 experimental control.

### Artifacts and checks

`processor.task_scope` implements the standalone experiment, separate from production retrieval.
Its 16 targeted tests pass with 90.98% module coverage. They check mixed-task positive precedence,
neutral background and non-target queries, literal supporting evidence, missing-route behavior,
candidate-independent priors, deterministic ties, six-cell output, protocol-before-scoring order,
network denial, immutable output and preservation of input files. Semantic correctness of the
heuristic is assessed separately above; passing software tests does not eliminate its false positives.

An independent calculation reproduced all 30 rankings and Recall/nDCG/zero-hit metrics at
10, 20, 50 and 100 under all three gold views. All source and judgment hashes remain unchanged.
The run computes features for 606 query-paper pairs; it performs zero model-inference calls.
End-to-end CPU timing was not instrumented separately from packet preparation.

Local outputs are under `data/experiments/qwen-pilot-v1/task-scope-stage1-v1/`:

- `baseline-audit/`: the 40 baseline pairs, 14 new decisions, reused decisions and lock files.
- `runs/`: frozen protocol/candidates, sentence-level features, full rankings, per-query metrics
  and report for every cell, including unsuccessful settings.
- `results-audit/`: 79 reviewed target pairs, 19 new decisions, supporting quotations and locks.
- `summary.json`: combined metric/relevance comparison, concrete rank changes and limitations.

The [tracked evidence](evidence/task_scope_stage1_20261029.json) contains the protocol, all grades,
confidence levels, rank changes, candidate thresholds, complete citation metrics and validation.
The next hypothesis to investigate is a prior that preserves the stronger MiniLM starting point,
with complete scoring features for union candidates and better handling of NLP negation/task
identity. That follow-up and the planned local Cross-Encoder subquery experiment were not run
in this first batch.

## Controlled Cross-Encoder and query experiments (2026-10-29)

**Outcome:** retain the production BM25+MiniLM default. The original-query controls reproduce
the earlier corrected-gold results. Query rewriting improves the Cross-Encoder, but no tested
configuration beats original MiniLM on five-question macro Recall@20. Three held-out questions
show no recall improvement for the train-selected local rewrite configuration. This is a small,
pool-constrained validation, not evidence of equivalence or full-corpus generalization.

### Protocol and independent entry points

New code is confined to `processor.controlled_rag`, `processor.controlled_validation`, and
`processor.query_variants`, with `experiments/controlled-rag-v1.json` as the bounded configuration.
Production routing, existing baseline implementation and original artifacts were not changed.
All entry points deny Python network connections and use existing local model files. No credentials
or `.env` are needed. Qwen is used only through the already-frozen original-query Top100 rankings.
New query/document embeddings use local MiniLM; reranking uses the same pinned local
`cross-encoder/ms-marco-MiniLM-L6-v2` ONNX model, CPU, batch 16, four threads, for every arm.

The primary controls are completed before query variants are scored:

- A: original MiniLM Top20, retaining Top100 for candidate diagnostics.
- B: original question + title + full abstract, reranking MiniLM Top100.
- C: identical scoring of the complete deduplicated MiniLM Top100 / Qwen dense Top100 union.

There is no retrieval-rank prior, missing-route penalty, keyword bonus, pre-CE fusion, or truncation
of the union to 100. Every candidate receives a CE score. Shared candidates use the same score
in B and C. A fresh independent forward pass also checks cached/shared score rankings.

Query templates accept **only the original question**. They cannot read gold, references, paper
IDs or document titles. All templates and the three validation IDs are frozen before the run.
The variants separately test:

- D/E: change only the CE query to a scope rewrite, keeping MiniLM/union candidates fixed.
- F/G: keep candidates fixed, use the original question plus three facet queries. Scores are
  `0.5 * original CE percentile + 0.5 * max(facet CE percentiles)`. Percentiles use a common
  reference candidate universe within each local/union comparison, after CE scoring.
- H: union original MiniLM Top100 with rewrite MiniLM Top100; use the original CE question.
- I: union original MiniLM Top100 with three subquery MiniLM Top100 lists; original CE question.
- J: I's candidates with F's original-anchored multiquery CE scoring.
- N: E's fixed union with explicit exclusion/negation in the rewritten CE query. This is a
  separate diagnostic, not a task-term reward or a validation-selected local configuration.

No rewritten Qwen queries were encoded. The KG rewrite includes graph completion as a possible
construction facet; that boundary and all subquery drift remain visible in `query-review.jsonl`
for human review. The held-out topics use the frozen generic rewrite, which retains their entire
original question. They are not additional tests of the hand-written KG/NLP topic templates.

### Five training questions: exploratory results

The original 1,024-paper / 3,232-chunk pool includes every **original** pilot gold paper by
construction. Corrected full gold has 389 query-reference pairs, of which five are outside the
pool. Those five remain in the primary denominator. `gold-repair-v2` is frozen; original and
corrected-in-pool views remain separately available. These are paper-level, binary citation
labels, not complete relevance judgments. All arms use the same strict published/updated cutoff,
survey exclusions, chunking, max-chunk paper aggregation, and macro averaging.

| Configuration | Corrected full Recall@20 | nDCG@20 | Candidate recall |
|---|---:|---:|---:|
| Frozen default BM25+MiniLM reference | 8.75% | 0.2828 | — |
| A: MiniLM | **10.68%** | 0.3340 | 40.50% |
| B: MiniLM Top100 + original CE | 6.37% | 0.2025 | 40.50% |
| C: MiniLM/Qwen union + original CE | 6.37% | 0.2047 | 50.01% |
| D: MiniLM Top100 + scoped CE | 9.79% | 0.3344 | 40.50% |
| E: union + scoped CE | 9.60% | 0.3340 | 50.01% |
| F: MiniLM Top100 + original/three-facet CE | 7.95% | 0.2376 | 40.50% |
| G: union + original/three-facet CE | 7.38% | 0.2335 | 50.01% |
| H: rewrite-expanded local candidates + original CE | 6.37% | 0.2051 | 47.71% |
| I: subquery-expanded local candidates + original CE | 6.37% | 0.2047 | **64.10%** |
| J: subquery-expanded candidates + anchored multiquery CE | 7.42% | 0.2292 | 64.10% |
| N: union + scoped CE with explicit negation | 10.21% | **0.3391** | 50.01% |

Per-question corrected gold hits in Top20 (divide by the shown gold count for Recall@20):

| Question | Gold | A | B | C | D | E | I | J | N |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Neuro-symbolic NLP | 46 | 6 | 3 | 3 | 5 | 5 | 3 | 5 | 6 |
| Seq2seq KG construction | 70 | 9 | 5 | 5 | 9 | 10 | 5 | 5 | 11 |
| Dialects | 59 | 12 | 9 | 9 | 9 | 8 | 9 | 10 | 9 |
| Legal NLP | 68 | 3 | 2 | 2 | 4 | 4 | 2 | 1 | 2 |
| Mathematical reasoning | 146 | 4 | 0 | 0 | 6 | 5 | 0 | 1 | 6 |

**Additional candidates are now allowed to contribute.** C has 606 question-paper candidates,
versus B's 500. Four MiniLM-Top100-external candidates enter the combined final Top20 lists;
one is corrected gold. It replaces another gold result, so C and B have identical per-question
hit counts. The complete candidate lists and every entered/lost gold ID are preserved.

The main training bottleneck is ordering, under this citation metric. MiniLM Top100 already
contains 26, 22, 33, 31 and 19 corrected gold papers. Its ideal Top20 oracle recall is 29.67%;
union/subquery expansion increases that oracle only to 29.81%, although candidate recall rises
substantially. More candidates alone cannot repair the observed CE Top20 ordering.

### Negation, direction and real-paper counterexamples

Three synthetic minimal-pair probes compare text-to-graph versus graph-to-text, neural+symbolic
versus symbolic-only language reasoning, and language tasks versus equation solving. Each is
scored with original, scoped and explicitly negated queries; all nine prefer the intended paper.
These are diagnostics, not new citation labels. The text-to-graph margin nevertheless decreases
from 1.356 (original) to 0.657 (scoped) and 0.556 (negated).

Real candidates demonstrate why those synthetic passes are insufficient:

- `2011.02415`, *A Neuro-Symbolic Method for Solving Differential and Functional Equations*,
  moves from E rank 25 to N rank 15 for the NLP question. Its abstract explicitly says it does
  not require a language model over symbolic mathematics; its task is equation solving.
- `2111.12038`, *Learning Symbolic Rules for Reasoning in Quasi-Natural Language*, moves from
  A rank 29 to D rank 12. Its abstract describes learned symbolic rules without establishing a
  neural component. The previous relevance audit classified it as adjacent, not direct.

Thus N's improved KG/NLP citation counts do not establish improved task relevance. Existing
relevance findings remain separate from citation metrics; no new human blind labels are claimed.

### Locked held-out validation

After training, D is selected by corrected-full Recall@20, then nDCG@20, among locally reproducible
CE arms. `selection-lock.json` records that it **does not beat MiniLM on training recall**.
Validation executes only A, B and locked D; no parameters are retuned on validation scores.
Three IDs were predeclared by SHA-256 ordering of `215:bounded-val:<survey_id>` over the frozen
validation split. Survey/group separation from training and test is checked.

The validation pool uses top-40 SQLite FTS results for each query-only variant plus 100
deterministically sampled eligible papers. It is saved before parsing gold labels for scoring:
356 papers, 1,224 local MiniLM chunks. No gold is injected. This introduces a lexical preselection
ceiling and is explicitly **not** a full-corpus dense benchmark. Temporal and survey filters are
unchanged. All three held-out Qwen query cache keys are absent, so C/E/G/N remain unvalidated.

| Validation question | Corrected gold | A/B/D hits@20 | A/B/D Recall@20 | Eligible pool gold coverage |
|---|---:|---:|---:|---:|
| Medical LLM development (`2405.13055`) | 34 | 2 / 2 / 2 | 5.88% / 5.88% / 5.88% | 8.82% |
| Data-centric healthcare models (`2401.02458`) | 85 | 0 / 0 / 0 | 0% / 0% / 0% | 2.35% |
| Biological flow matching (`2507.17731`) | 86 | 9 / 9 / 9 | 10.47% / 10.47% / 10.47% | 10.47% |

Macro Recall@20 is **5.45% for all three**. nDCG@20 is 0.228585 / 0.225213 / 0.228610 for A/B/D.
The tiny nDCG difference for D is not a demonstrated improvement. Pool gold coverage averages
7.21%; MiniLM Top100 oracle recall is only 5.84%. The low coverage and three-topic sample severely
limit conclusions. Training and validation absolute recall must not be directly compared as a
generalization drop: their pools were constructed differently.

### Inputs, latency, checks and human review

Every CE pair is audited for complete question preservation and complete document-token coverage
across overlapping windows (512 tokens, 64-token overlap, maximum window logit). Training has
5,022 distinct ranking pairs; six exceed one window, the largest has 557 tokens, and none loses
document tokens. Validation has 633 pairs, at most 503 tokens, without overflow. MiniLM encoding
retains the existing reject-over-256 policy instead of silently truncating inputs. A separate
full-tokenization audit covers all 4,456 train/validation chunks: maximum 177 tokens, maximum
encoded query length 41 tokens, and zero over-limit inputs.

Recorded training mean fresh CPU CE latency is 9.28 seconds for MiniLM Top100 and 10.43 seconds
for the union, with considerable single-run variation. These are actual forward-pass timings,
not cache lookups or production service benchmarks. Cached-query MiniLM retrieval averages
0.013 seconds on this small pool; held-out local query encoding plus retrieval averages 0.239
seconds. Validation document encoding takes 73.14 seconds offline. Model load and production
network/index service overhead are excluded. Per-query timings distinguish fresh inference,
shared cached scores, query encoding and search. Variant replay timings are cache-assisted and
must not be presented as cold online latency.
The artifact's `per-query.ranking_seconds` is not end-to-end latency: A records retrieval,
query variants record only sorting, and B/C have zero placeholders. Use `timings.jsonl` for CE
forward-pass measurements and the separate latency summary in the tracked evidence.

Seventy-one relevant offline tests pass (53 processor, 18 common); Ruff passes for the new source
and test files. Independent arithmetic reproduces all 183 per-query/gold-view metric rows at
10/20/50/100, all candidate counts/recalls and new-candidate contributions. Output checksums and
recorded source snapshots are verified. The old original-query controls reproduce under all
three gold views. Initial exploration is retained under `controlled-rag-v1`; the final audited
artifacts, latency measurements, diagnostics and held-out results are `controlled-rag-v2`.

The final folder contains `train/` and `validation/` with `report.json`, `per-query.jsonl`,
`rankings.jsonl`, `candidates.jsonl`, `scores.jsonl`, `timings.jsonl` and frozen protocols.
`blind-review/train.html` and `blind-review/validation.html` provide 218 and 88 shuffled,
deduplicated question-paper pairs. They expose no method/rank/gold, allow topic filtering,
and export JSONL grades, confidence, evidence and reasons. Send reviewers only the HTML or
`blind-papers.jsonl` plus the empty judgment template; withhold `blind-key-private.jsonl`.
Human judgments remain pending. The [tracked evidence](evidence/controlled_rag_20261029.json)
contains all summary and per-question results, contributions, validation limits and probes.

Reproduce from the repository root, choosing fresh output paths:

```powershell
$env:PYTHONUTF8 = '1'
$env:PYTHONPATH = (Resolve-Path src/data-processor).Path
$py = '.\src\data-processor\.venv\Scripts\python.exe'
& $py -m processor.controlled_rag --pilot data/experiments/qwen-pilot-v1 `
  --repaired data/experiments/qwen-pilot-v1/gold-repair-v2 `
  --config src/data-processor/experiments/controlled-rag-v1.json `
  --model .local/models/ms-marco-MiniLM-L6-v2 --mini-model .local/models/minilm `
  --embedding-cache data/experiments/embedding-cache/minilm `
  --output data/experiments/controlled-rag-reproduction/train
& $py -m processor.controlled_validation --dataset data/processed/v1 `
  --corpus data/interim/corpus.sqlite --repaired data/experiments/qwen-pilot-v1/gold-repair-v2 `
  --config src/data-processor/experiments/controlled-rag-v1.json `
  --selection data/experiments/controlled-rag-reproduction/selection-lock.json `
  --model .local/models/ms-marco-MiniLM-L6-v2 --mini-model .local/models/minilm `
  --embedding-cache data/experiments/embedding-cache/minilm `
  --output data/experiments/controlled-rag-reproduction/validation
```

The training command optionally accepts `--reuse-ce-cache <verified-local-cache-directory>`.
Cache keys bind query, full title/abstract, model and scoring implementation. Output directories
are immutable; incomplete `.building` directories are retained for inspection. Limits cap queries,
candidates, local inference pairs and validation pool size. No paid or full-experiment flag exists.

**Decision:** do not add an iterative supplemental-search loop or evidence-citing answer generator
yet. First complete blind relevance review and improve faithful task ordering; the next validation
pool should also have better gold-blind coverage under a declared local budget. Adding generation
now would not resolve the observed retrieval limitation. No default replacement is justified.
