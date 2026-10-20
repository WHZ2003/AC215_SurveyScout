# data/

Everything the pipeline writes. Only this README and the `.dvc` pointer files are in git; DVC
stores the contents in Google Cloud Storage (see [docs/data_versioning.md](../docs/data_versioning.md)).

```text
data/
├── raw/
│   ├── arxiv/<version>/papers.jsonl      data-collector: paper records from the arXiv API
│   ├── arxiv/LATEST                      the version the processor uses by default
│   └── s2/<version>/citations.jsonl      data-collector: citation edges from Semantic Scholar
├── library/
│   ├── papers/<arxiv_id>.md              data-processor: one file per paper (grep, read_paper)
│   ├── cards.jsonl                       paper cards written by agent system 1
│   └── manifest.json                     library version and the raw versions it came from
└── processed/
    ├── chunks-<method>.jsonl             chunks with their search metadata
    ├── embeddings-<method>-<model>.jsonl one vector per chunk
    ├── index.json                        the Chroma collection and embedder the MCP service uses
    ├── concepts-<method>-<extractor>.jsonl the concepts of every chunk, for the graph index
    └── graph.json                        the graph index loaded into PostgreSQL: version, counts
```

Every folder carries a manifest with its version id, its inputs' version ids, its parameters and
the sha256 of its files, so any answer can be traced back to the raw snapshot it came from.
PostgreSQL (the library tables and the graph index) and Chroma are indexes rebuilt from these
files; they live in Docker named volumes.
