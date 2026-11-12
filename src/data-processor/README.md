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
| `graph` | existing chunks, cached concepts and citations | five auxiliary SQL graph tables, concept caches and `processed/graph.json`; preserves library and memory tables |
| `all` | | every step in order; what `docker compose up` runs |

## Design notes

- **One file per paper.** `library/papers/<id>.md` holds the metadata, abstract, card and the
  citations within the library. Agents read it with `read_paper` and search it with
  `grep_papers`; people can open it. It is the source of truth; PostgreSQL and Chroma are
  indexes rebuilt from it.
- **Chunking** (L05), the three methods of the llm-rag tutorial: `recursive` cuts between
  paragraphs, sentences, then words; `char` cuts every N characters; `semantic` embeds each
  sentence with its neighbours and cuts where consecutive windows are far apart (above the 95th
  percentile of the distances), then applies the size limit. The first two keep an overlap.
  Abstracts give one or two chunks per paper; the collection name records the method.
- **The embedder is recorded** in the collection metadata and in `processed/index.json`. The
  mcp-service embeds queries with the same model, from `surveyscout_common.embeddings`.
- **Cards** are written once per paper by `heuristic` (sentence selection, free), `openai`
  (structured output) or `deepseek` (JSON mode validated against the card schema, the review's
  default provider). A model writer replaces heuristic cards; `CARD_LIMIT` bounds the cost and
  `CARD_WORKERS` model calls run at once.

## Run

```bash
make pipeline                          # from the repository root: collect, then process
src/data-processor/docker-shell.sh   # the dev image on the compose network, code mounted
python -m processor.cli all
python -m processor.cli cards --provider deepseek --limit 50
python -m processor.cli index-db       # copy the new cards into PostgreSQL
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
| `CHUNK_METHOD`, `CHUNK_SIZE`, `CHUNK_OVERLAP` | `recursive`, `char` or `semantic`; size and overlap in characters | `recursive`, `1000`, `100` |
| `CARD_PROVIDER`, `CARD_LIMIT`, `CARD_WORKERS` | card writer (`heuristic`, `openai`, `deepseek`, `none`), how many new cards, model calls at once | `heuristic`, all, `8` |
| `DEEPSEEK_API_KEY`, `DEEPSEEK_MODEL`, `DEEPSEEK_BASE_URL` | for `deepseek` cards; the official endpoint or OpenRouter | unset, `deepseek-flash`, `https://api.deepseek.com` |
| `GRAPH_EXTRACTOR` | `heuristic`, `openai`, or `none`; local bootstrap always uses `heuristic` | `heuristic` |
| `GRAPH_MAX_DF_RATIO`, `GRAPH_NEIGHBORS` | common-concept exclusion (minimum document-frequency cutoff 2), maximum concept neighbors per paper | `0.1`, `10` |
| `OPENAI_API_KEY`, `OPENAI_MODEL` | for the openai embedder and cards | unset, `gpt-5.6-luna` |
