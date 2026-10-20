# Data versioning

Two layers, as MS2 asks ("snapshot IDs, file versions, or a tool like DVC"):

1. **Version ids and manifests, written by the pipeline itself.** Every output folder has a
   `manifest.json` with a readable, content-addressed version id, the version ids of its
   inputs, its parameters, its counts and the sha256 of its files.
2. **DVC with a Google Cloud Storage remote**, as in the course's data-versioning tutorial. The
   data lives in the bucket; git keeps the small `.dvc` pointer files and tags the versions.

## Version ids

`<kind>-<UTC date>-<first 8 hex digits of a hash of parameters and content>`, for example:

| Folder | Example id | Inputs it names |
|---|---|---|
| `data/raw/arxiv/<id>/` | `arxiv-20261011-471b9b36` | none: the query parameters |
| `data/raw/s2/<id>/` | `s2-20261011-6850c5f7` | the arxiv snapshot |
| `data/library/` | `library-20261018-61546dde` | the arxiv and s2 snapshots, the cards |
| `data/processed/chunks-*.json` | `chunks-20261011-42222593` | the arxiv snapshot and the library |
| `data/processed/embeddings-*.json` | `embeddings-20261011-2a9eec12` | the chunks |
| `data/processed/index.json` | `index-20261011-0b0f1be4` | the library, chunks, embeddings, collection |

The date is when that content was first produced. A stage whose inputs and output are unchanged
keeps its existing version, date included, so running the pipeline again on another day does not
mint new versions (and the review memory, which records the library version it read, stays
valid). A citation snapshot that missed some papers because Semantic Scholar rate-limited the
collector records `papers_failed` in its manifest, and the next run collects it again instead of
reusing it.

## Which data version each container uses

| Container | Reads | Writes |
|---|---|---|
| data-collector | nothing | `raw/arxiv/<id>`, `raw/s2/<id>`, and the `LATEST` pointers |
| data-processor | `raw/arxiv/LATEST` (or `--snapshot <id>`) | `library/`, `processed/` (with `index.json` and the concept graph's `graph.json`), PostgreSQL, Chroma |
| mcp-service | `processed/index.json`: the collection, the embedder, the index version; `processed/graph.json`: the graph version | nothing |
| api-service | whatever the mcp-service serves; `GET /api/v1/status` reports the versions | nothing |

`GET /api/v1/status` and the MCP tool `library_stats` return the library and index versions in
use, so every review can be traced back to the raw snapshot it searched.

## DVC workflow

DVC is initialized in the repository with the remote `gs://ac215-surveyscout-data/dvc_store`.
Create the bucket once (names are global, so prefix them; L10), then run DVC in its container:

```bash
gcloud storage buckets create gs://ac215-surveyscout-data --location=us-central1
make data-version           # a shell with dvc, the repository at /repo, the key at /secrets
```

Inside that shell:

```bash
dvc add data/raw data/library data/processed
git add data/raw.dvc data/library.dvc data/processed.dvc data/.gitignore
git commit -m "Dataset v1: 500 cs.CL/cs.LG papers from 2024, library-20261018-61546dde"
git tag -a dataset_v1 -m "arxiv-20261011-471b9b36"
dvc push
```

Anyone gets that exact data back with:

```bash
git checkout dataset_v1
make data-version
dvc pull
```

PostgreSQL and Chroma are not versioned: they are indexes, rebuilt from `data/` by
`make pipeline`.
