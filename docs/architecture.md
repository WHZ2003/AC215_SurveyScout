# Architecture

SurveyScout answers a research question with a literature map built from an arXiv library. The
main contribution is the workflow around the models, following the course note on agent-harness
projects and the TF's advice from the first meeting: two agent systems, hybrid retrieval, Jev as
the relevance classifier, OpenAI models without fine-tuning (or DeepSeek, the same way), and
Codex over MCP as the baseline.

## Services

```mermaid
flowchart LR
    subgraph pipeline [Data pipeline, runs to completion]
        C[data-collector<br/>arXiv API, Semantic Scholar] --> R[(data/raw<br/>versioned snapshots)]
        R --> P[data-processor<br/>agent system 1: library upkeep]
        P --> L[(data/library<br/>one file per paper, cards)]
        P --> PG[(PostgreSQL<br/>papers, authors, categories,<br/>citations, cards,<br/>graph index: concepts, links,<br/>communities)]
        P --> CH[(Chroma<br/>chunk vectors)]
    end
    subgraph serving [Serving]
        M[mcp-service<br/>FastMCP tools] --> L
        M --> PG
        M --> CH
        A[api-service<br/>FastAPI + agent system 2:<br/>the review harness] -->|MCP| M
        A -->|noul questions| J[Jev, TypeSafe]
        A -->|structured outputs| O[OpenAI or DeepSeek]
        F[frontend-app<br/>Next.js] -->|HTTP| A
        X[Codex baseline] -->|MCP| M
    end
```

| Service | Port | Course topic |
|---|---|---|
| data-collector | | containers, data collection (L02 to L04, L10) |
| data-processor | | RAG: chunking, embedding, vector DB, graph index (L05); agent system 1 |
| postgres, chromadb | 8001 for Chroma | course stack (L01): PostgreSQL and Chroma |
| mcp-service | 8080 | tools and MCP (L06) |
| api-service | 9000 | agents, context engineering, harness, evaluation (L06, L07) |
| frontend-app | 3000 | the app skeleton (MS2), Next.js as in the cheese app |
| data-versioning | | DVC with a GCS remote (data-versioning tutorial) |

Each runs in its own container with its own `pyproject.toml` and `uv.lock` (L01, L09). The
Python services share one small package, `src/common`, with the data contracts: paper records,
the library's tables, the embedding models and the manifests (L09: the contract in one place).

## Agent system 1: keeping the library

The TF suggested that the library itself be maintained by agents, so that the review never
starts from raw text: summarize every paper once, build metadata and a graph table, and allow
pre-filtering before vector search. The data-processor implements the first version:

1. **One file per paper** in `data/library/papers/`, with metadata, abstract, card and the
   citations within the library. Agents read it with `read_paper` and search it with
   `grep_papers`: the "file system" side of hybrid retrieval, where we trust the model's keywords.
2. **A card per paper**, written once: contribution, method, setting, key result, limitation.
   The heuristic writer is free; the OpenAI writer is better and bounded by `CARD_LIMIT`.
3. **Graph tables** in PostgreSQL: papers, authors, categories and citation edges from Semantic
   Scholar. They answer `filter_papers` and `get_neighbors`: finding papers through the graph.
4. **A vector index** in Chroma for `search_papers`: the semantic side, where we trust the
   embedding.
5. **A graph index** in PostgreSQL, built from the same chunks (`processor/graph.py`):
   - **Concepts:** extracted from every chunk. The heuristic keeps phrases between stopwords and
     names such as RAG or LoRA; with `GRAPH_EXTRACTOR=openai`, an OpenAI model extracts them.
   - **Links:** papers are linked when they share specific concepts, weighted by idf (one
     shared word is not enough), and when they cite each other.
   - **Communities:** groups of linked papers found by Louvain modularity, each named by its
     most typical concepts.

   `graph_search` serves this index together with the vectors (below), so a paper the
   embedding ranks low can still be found through the concepts it shares with the best hits.

### Graph search

```mermaid
flowchart LR
    Q[Query, filters] --> V[vector: nearest chunks<br/>in Chroma]
    Q --> C[concept: papers holding<br/>the query's concepts]
    V --> F1[fuse: reciprocal<br/>rank fusion]
    C --> F1
    F1 -- best 5 as seeds --> G[graph: one step along<br/>shared concepts and citations]
    V --> F2[fuse all three]
    C --> F2
    G --> F2
    F2 --> R[papers, with signals,<br/>concepts and links]
```

Every signal applies the same year and category filters. Reciprocal rank fusion uses ranks only,
so a cosine similarity and a sum of idf never need one scale, and a paper that several signals
find rises above one that a single signal ranks high. Each result keeps its best chunk and its
similarity, so the relevance step sees the same fields whichever signal found it.

Next steps for this system: LLM cards and LLM concepts for the whole corpus, full-text pages when
the TF's "every page" advice is adopted, a denser citation graph (citations within the library
are still few), and contradiction checks between cards (an NLI model, MS3).

## Agent system 2: the review harness

```mermaid
flowchart TD
    Q[Question] --> PL[Planner, LLM<br/>subtopics and queries]
    PL --> S[graph_search via MCP<br/>vectors + concept graph,<br/>new papers only]
    S --> J{Relevance<br/>Jev noul probability}
    J -- above accept --> CA[Card<br/>library card, else LLM]
    J -- middle band --> AD[Adjudicator, LLM] --> CA
    J -- below reject --> RJ[Rejected]
    CA --> LG[(Ledger<br/>cards, coverage, novelty)]
    LG --> RP{Re-planner, LLM<br/>coverage table only}
    RP -- under-covered --> S
    RP -- novelty below threshold twice,<br/>budget, or nothing left --> SY[Synthesizer, LLM<br/>cards only]
    SY --> V{Verifier, code<br/>every citation is a card}
    V -- fail --> SY
    V --> REP[Report]
```

### Who decides what (L07 action boundary)

| Decision | Decided by | Why there |
|---|---|---|
| subtopics, queries, what to search next | LLM | open-ended, needs language |
| is a paper relevant | Jev | a calibrated probability, cheap, no text generated |
| uncertain papers | LLM adjudicator | only the middle band reaches the expensive model |
| the loop, rounds, budget, when to stop | harness code | predictable, auditable |
| which citations survive | harness code | an invented citation is the costliest error |

### What each step sees (L07 context engineering)

| Step | Sees | Never sees |
|---|---|---|
| planner, re-planner | the question, the coverage table | any paper text |
| relevance | the question, one paper's title and snippet | other papers, the ledger |
| carder | one paper's library entry | other papers |
| synthesizer | the cards of one subtopic | abstracts, rejected papers |

These views are functions in `api/harness/context.py`, and tests check them.

### Failure handling

| Failure | Detection | Handling |
|---|---|---|
| a query finds nothing new | zero new papers | the subtopic is marked done (sparse) |
| a citation is not a card | verifier regex | removed and listed; the section is rewritten once |
| the LLM budget is used | counter in `Harness.ask` | stop; report from the cards so far, marked partial |
| the library is unreachable or a tool errors | exception | the run ends `failed` with the error |
| the index is rebuilt while serving | `index.json` version changes | the MCP server reopens the collection |
| the graph index is empty | no concept or graph hits | `graph_search` returns the vector ranking |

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
| ablations | vector retrieval instead of the graph index (`retrieval: vector`); relevance by LLM instead of Jev; no re-planning; raw snippets instead of cards; no verifier |

Every run records its events and budget in its state, so outcome, trajectory and cost (L07) can
be compared run by run.

## Milestone roadmap

| Milestone | What this repository adds |
|---|---|
| MS2 (10/20) | this skeleton: containers, compose, DVC, RAG pipeline with a graph index, MCP tools, harness, app |
| MS3 (11/12) | gold sets and the evaluation runner; relevance baselines; W&B tracking; Vertex AI pipeline; Cloud Run |
| MS4 (12/1) | React views for the report and the comparison; CI with GitHub Actions; coverage at least 50% |
| MS5 (12/11) | Kubernetes; CI/CD; scheduled re-collection and re-indexing with a quality gate |
