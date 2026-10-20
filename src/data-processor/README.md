# data-processor

Turns a raw snapshot into the library and its indexes. Every step writes a manifest and skips
itself when nothing changed, so running the pipeline again is cheap.

| Command | Reads | Writes |
|---|---|---|
| `build-library` | `raw/arxiv`, `raw/s2` | `library/papers/<id>.md`, `library/manifest.json` |
| `cards` | the library | `library/cards.jsonl`: one paper card per paper (agent system 1) |
| `index-db` | the library | PostgreSQL: papers, authors, categories, citations, cards (the graph tables) |
| `chunk` | the papers | `processed/chunks-<method>.jsonl` |
| `embed` | the chunks | `processed/embeddings-<method>-<embedder>.jsonl` |
| `load` | chunks and vectors | a Chroma collection, recorded in `processed/index.json` |
| `graph` | the chunks | `processed/concepts-<method>-<extractor>.jsonl`; PostgreSQL: concepts, paper links, communities (the graph index), recorded in `processed/graph.json` |
| `all` | | every step in order; what `docker compose up` runs |

## Design notes

- **One file per paper.** `library/papers/<id>.md` holds the metadata, abstract, card and the
  citations within the library. Agents read it with `read_paper` and search it with
  `grep_papers`; people can open it. It is the source of truth; PostgreSQL and Chroma are
  indexes rebuilt from it.
- **Chunking** (L05): `recursive` cuts between paragraphs, sentences, then words; `char` cuts
  every N characters. Both keep an overlap. Abstracts give one or two chunks per paper.
- **The embedder is recorded** in the collection metadata and in `processed/index.json`. The
  mcp-service embeds queries with the same model, from `surveyscout_common.embeddings`.
- **Cards** are written once per paper by `heuristic` (sentence selection, free) or `openai`
  (structured output, better). A model writer replaces heuristic cards; `CARD_LIMIT` bounds the cost.
- **The graph index** (`processor/graph.py`) is built from the same chunks as the vectors.
  - **Concepts:** taken from every chunk by `heuristic` (phrases between stopwords, plus names
    such as RAG or LoRA; the code in `surveyscout_common.concepts`, which the mcp-service also
    runs on queries) or by `openai` (one structured call per chunk).
  - **Links:** two papers are linked when they share specific concepts (two concepts, or one
    phrase), weighted by idf; concepts in more than `GRAPH_MAX_DF_RATIO` of the papers link
    nothing. Each paper keeps its `GRAPH_NEIGHBORS` strongest links. Citations within the
    library are links too.
  - **Communities:** found by Louvain modularity, in a fixed order so every run agrees.
    Label propagation put all 500 papers into one community; Louvain finds 14 topics in the
    same corpus.
  - **Caching:** extraction is kept and redone only when the chunks or the extractor change;
    the graph is rebuilt from it. `index-db` empties the graph tables, since their rows point at
    papers, and `graph` refills them.

## Run

```bash
make pipeline                          # from the repository root: collect, then process
cd src/data-processor && sh docker-shell.sh   # a shell on the compose network, code mounted
python -m processor.cli all
python -m processor.cli cards --provider openai --limit 50
python -m processor.cli graph --extractor openai     # concepts from a model; costs one call per chunk
```

Tests run without any service: SQLite, a local Chroma, and the hashing embedder.

```bash
cd src/data-processor && uv run pytest
```

## Settings

| Variable | Meaning | Default |
|---|---|---|
| `DATABASE_URL` | SQLAlchemy URL of PostgreSQL | the compose `postgres` service |
| `CHROMA_HOST`, `CHROMA_PORT` | the Chroma server; empty host means a local folder | `chromadb`, `8000` |
| `EMBEDDER` | `minilm`, `openai`, `vertex`, `hashing` | `minilm` |
| `CHUNK_METHOD`, `CHUNK_SIZE`, `CHUNK_OVERLAP` | chunking | `recursive`, `1000`, `100` |
| `CARD_PROVIDER`, `CARD_LIMIT` | card writer and how many new cards | `heuristic`, all |
| `GRAPH_EXTRACTOR` | concept extractor: `heuristic`, `openai`, `none` (no graph index) | `heuristic` |
| `GRAPH_MAX_DF_RATIO`, `GRAPH_NEIGHBORS` | how common a linking concept may be; links kept per paper | `0.1`, `10` |
| `OPENAI_API_KEY`, `OPENAI_MODEL` | for the openai embedder, cards and concepts | unset, `gpt-5.6-luna` |
