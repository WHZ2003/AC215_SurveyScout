# Architecture

SurveyScout answers a research question with a literature map built from an arXiv library. The
main contribution is the workflow around the models, following the course note on agent-harness
projects and the TF's advice from the first meeting: two agent systems, hybrid retrieval, Jev as
the relevance classifier, API models in the review workflow, and Codex over MCP as the baseline.
Since MS3 one model is fine-tuned: a small Gemini model that writes the paper cards
([model-training](../src/model-training/README.md)).

The application around it (screens, API contract, data flow, sequence and code organization) is
described in [design.md](design.md).

The MS1 design this refines:

![MS1 workflow: components by type, decision points, the re-planning loop, failure handling](images/workflow_ms1.png)

## Services

```mermaid
flowchart LR
    subgraph pipeline [Data pipeline, runs to completion]
        C[data-collector<br/>arXiv API, Semantic Scholar] --> R[(data/raw<br/>versioned snapshots)]
        R --> P[data-processor<br/>agent system 1: library upkeep]
        P --> L[(data/library<br/>one file per paper, cards)]
        P --> PG[(PostgreSQL<br/>papers, authors, categories,<br/>citations, cards)]
        P --> CH[(Chroma<br/>chunk vectors)]
    end
    subgraph serving [Serving]
        M[mcp-service<br/>FastMCP tools, BM25 index] --> L
        M --> PG
        M --> CH
        A[api-service<br/>FastAPI + agent system 2:<br/>the review harness] -->|MCP| M
        A -->|noul questions| J[Jev, TypeSafe]
        A -->|JSON / structured outputs| O[DeepSeek, OpenAI or Gemini]
        A --> MEM[(PostgreSQL<br/>runs, evidence, memory, contexts)]
        F[frontend-app<br/>Next.js] -->|HTTP| A
        X[Codex baseline] -->|MCP| M
    end
```

| Service | Port | Course topic |
|---|---|---|
| data-collector | | containers, data collection (L02 to L04, L10) |
| data-processor | | RAG: chunking, embedding, vector DB (L05); agent system 1 |
| postgres, chromadb | 8001 for Chroma | course stack (project template): PostgreSQL and Chroma |
| mcp-service | 8080 | tools and MCP (L06) |
| api-service | 9000 | agents, context engineering, harness, memory, evaluation (L06, L07) |
| frontend-app | 3000 | the app skeleton (MS2), Next.js as in the cheese app |
| data-versioning | | DVC with a GCS remote (data-versioning tutorial) |

Each runs in its own container with its own `pyproject.toml` and `uv.lock` (L01, L09), built in
three stages: `build` (uv installs `/opt/venv`), `dev` (adds the tests) and `run` (only the
environment and the code). The Python services share one small package, `src/common`, with the
data contracts: paper records, the library's tables, the embedding models and the manifests
(L09: the contract in one place).

## Agent system 1: keeping the library

The TF suggested that the library itself be maintained by agents, so that the review never
starts from raw text: summarize every paper once, build metadata and a graph table, and allow
pre-filtering before vector search. The data-processor implements the first version:

1. **One file per paper** in `data/library/papers/`, with metadata, abstract, card and the
   citations within the library. Agents read it with `read_paper` and search it with
   `grep_papers`: the "file system" side of hybrid retrieval, where we trust the model's keywords.
2. **A card per paper**, written once: contribution, method, setting, key result, limitation.
   The heuristic writer is free; the model writers (DeepSeek or OpenAI) are better and bounded
   by `CARD_LIMIT`, and replace heuristic cards when they run.
3. **Graph tables** in PostgreSQL: papers, authors, categories and citation edges from Semantic
   Scholar. They answer `filter_papers` and `get_neighbors`: finding papers through the graph.
4. **Two indexes for `search_papers`**: chunk vectors in Chroma (chunked by the recursive,
   character or semantic method) and, in the MCP server, BM25 over titles and abstracts. Hybrid
   search fuses their rankings with reciprocal rank fusion after the metadata filters, and can
   add the papers that cite or are cited by the top hits.

Next steps for this system: LLM cards for the whole corpus, full-text pages when the TF's "every
page" advice is adopted, topic and method tags as more graph edges, and contradiction checks
between cards (an NLI model, MS3).

## Agent system 2: the review harness

```mermaid
flowchart TD
    Q[Question] --> PL[Planner, LLM<br/>subtopics and queries]
    PL --> S[search_papers via MCP<br/>hybrid, new papers only]
    S --> J{Relevance, per paper:<br/>Jev or the LLM judges<br/>every open subtopic at once}
    J -- above accept --> CA[Card<br/>library card, else LLM]
    J -- middle band --> AD[Adjudicator, LLM<br/>that pair only] --> CA
    J -- below reject --> RJ[Rejected for that subtopic]
    CA --> LG[(Ledger<br/>cards, topic memberships,<br/>coverage, novelty)]
    LG --> RP{Re-planner, LLM<br/>coverage table only}
    RP -- under-covered: new queries --> S
    RP -- a lead: grep a term,<br/>follow citations --> LD[grep_papers or get_neighbors<br/>via MCP, same filters] --> J
    RP -- novelty below threshold twice,<br/>budget, or nothing left --> SY[Synthesizer, LLM<br/>cards and their abstracts]
    SY --> V{Verifier, code<br/>every citation is a card}
    V -- fail --> SY
    V --> REP[Report]
```

Every step is checkpointed, so a run that fails or is interrupted resumes without paying for
completed steps again, and the runs of one project share their constraints and findings
([memory.md](memory.md)).

### Who decides what (L07 action boundary)

| Decision | Decided by | Why there |
|---|---|---|
| subtopics, queries, what to search next | LLM | open-ended, needs language |
| which library tool fills a gap: another query, grep a term, follow a paper's citations | LLM proposes, code checks and runs | the model knows what is missing; the harness keeps the tools, ids and filters valid |
| which subtopics a paper supports | Jev, one request per paper; or the LLM, one call per batch of six papers | calibrated probabilities, no text generated; batches keep a review within its call budget |
| whether an LLM's "relevant" is backed by the paper | code: the quote must be in the title or abstract | a judgement the model cannot ground in the paper's words is not accepted |
| uncertain (paper, subtopic) pairs | LLM adjudicator | only the middle band reaches the expensive call |
| the loop, rounds, budget, when to stop | harness code | predictable, auditable |
| which citations survive | harness code | an invented citation is the costliest error |

### What each step sees (L07 context engineering)

| Step | Sees | Never sees |
|---|---|---|
| planner, re-planner | the question, the coverage table (five recent queries per subtopic), ids and titles of the best three papers per subtopic | any paper text |
| relevance | the question, one paper's title and snippet, the subtopics | other papers, the ledger |
| carder | one paper's library entry | other papers |
| synthesizer | the cards of one subtopic and their original abstracts | rejected papers, other subtopics |

One context builder assembles every call: the role's material, the user's constraints and the
project memories that apply, within an input budget, recording what it left out and why. A
source the prompt already quotes is referenced but not repeated. The role views are functions
in `api/harness/context.py`, and tests check them.

### Failure handling

| Failure | Detection | Handling |
|---|---|---|
| Semantic Scholar rate-limits | HTTP 429 | backoff and retries; a batch that still fails is skipped, recorded, and collected again on the next run |
| a query finds nothing new | zero new papers | the subtopic is marked done (sparse) |
| the model skips a subtopic when screening | missing judgement | counted as not supported, logged as `screen_gap` |
| a citation is not a card | verifier regex | removed and listed; the section is rewritten once |
| the LLM budget runs low | calls left versus sections to write | searching stops early so the report is still written by the model |
| the LLM budget is used anyway | counter in the harness | stop as `partial`: the report so far is shown, and the run resumes with a larger budget |
| a context exceeds the input budget | estimate before the call | the screening window or the section is split into fewer whole papers; only a single paper that is still too large stops the run as `needs_split` |
| the service stops mid-run | lease and checkpoint | the run becomes `interrupted` and can be resumed |
| the library is unreachable or a tool errors | exception | the run ends `failed` with the error |
| the index is rebuilt while serving | `index.json` version changes | the MCP server reopens the collection |

## Evaluation plan (from MS1)

Gold sets come from survey papers: a survey's references in the library are the papers a good
review should find, and `year_max` hides everything published after the survey. Metrics: recall
of the gold references, precision, citation validity, cost (LLM calls, relevance calls, tool
calls). Configurations:

| Configuration | What it is |
|---|---|
| B0 | one search with the question, top k |
| B1 | an LLM writes five queries once; union of results |
| Codex + MCP | the TF's baseline: Codex with the same library tools (docs/baseline_codex.md) |
| SurveyScout | the full harness |
| ablations | relevance by LLM instead of Jev; semantic instead of hybrid retrieval; one screening call per pair instead of per paper; no re-planning; raw snippets instead of cards; no verifier |

Every run records its events, contexts and budget, so outcome, trajectory and cost (L07) can be
compared run by run.

## Changes since MS1

The design is the [MS1 workflow](images/workflow_ms1.png), refined with the TF's feedback and
what building it taught us.

| MS1 plan | Now | Why |
|---|---|---|
| train a relevance classifier | Jev as the relevance model, the LLM as its comparison | calibrated probabilities without generating text |
| one relevance call per paper and subtopic | one call judges a batch of papers against every subtopic | a review fits its call budget |
| fine-tune a model | API models (DeepSeek by default) in the review workflow; one small model is fine-tuned to write paper cards ([model-training](../src/model-training/README.md)) | the contribution is the workflow; cards are written once per paper for the whole corpus, so the writer has to be cheap; the two tuning runs matched the base model and did not beat it, so the data-processor's card writer is unchanged |
| one pipeline | two agent systems: the library, then the review | the library is prepared once for every review |
| vector retrieval | hybrid retrieval, metadata filters, citation and concept graphs | a vector database alone misses exact terms and links |
| a simple baseline | B0, B1 and Codex with the same MCP tools | a strong agent with the same tools is the fair comparison |
| an in-memory ledger | persistent runs, evidence and project memory | runs resume, and a project's runs build on each other |
| 200k to 400k abstracts | 500 abstracts while the workflow is built | the pipeline scales by settings; MS3 grows the corpus |

The TF's MS1 feedback and where it stands: a trained reranker comes in MS3, on gold sets from
survey papers; the library already carries cards, citation tables, concepts and communities
for pre-filtering, and LLM-written labels come next; the re-planner refines the search from the
coverage it finds and may grep a term or follow a paper's citations.

## Milestone roadmap

| Milestone | What this repository adds |
|---|---|
| MS2 (10/20) | containers, compose, versioned data, RAG pipeline with hybrid retrieval, MCP tools, the persistent harness, the app |
| MS3 (11/12) | gold sets and the evaluation runner; relevance baselines; W&B tracking; Vertex AI pipeline; Cloud Run |
| MS4 (12/1) | the application design ([design.md](design.md)); loading, empty and error states; integration and browser system tests; CI with GitHub Actions |
| MS5 (12/11) | Kubernetes; CI/CD; scheduled re-collection and re-indexing with a quality gate |
