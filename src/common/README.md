# surveyscout-common

The contract every service agrees on. It is a small Python package, installed into each service
by path, so a paper record or an embedding model is defined once.

| Module | What it defines | Used by |
|---|---|---|
| `records.py` | `PaperRecord`, `CitationEdge`, `PaperCard`, arXiv id rules | all services |
| `manifest.py` | data version ids and manifests with file hashes | data-collector, data-processor |
| `library_schema.py` | the PostgreSQL tables of the library (papers, authors, categories, citations, cards) and of its graph index (concepts, paper links, communities) | data-processor, mcp-service |
| `embeddings.py` | the embedding models, so documents and queries use the same one | data-processor, mcp-service |
| `concepts.py` | the concept extractor of the graph index, so papers and queries are read the same way | data-processor, mcp-service |

Run its tests:

```bash
cd src/common
uv run pytest
```
