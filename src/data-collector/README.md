# data-collector

Collects the raw data of SurveyScout into versioned snapshots under `data/raw/`:

| Command | Source | Output |
|---|---|---|
| `arxiv` | arXiv API, papers in some categories and a date range | `raw/arxiv/<version>/papers.jsonl` |
| `kaggle` | the Kaggle arXiv metadata snapshot, for the full corpus | `raw/arxiv/<version>/papers.jsonl` |
| `references` | Semantic Scholar, the references of every paper | `raw/s2/<version>/citations.jsonl` |
| `all` | `arxiv` then `references`; what `docker compose up` runs | both |

Each snapshot folder has a `manifest.json` with its version id, parameters, counts and the
sha256 of its file; `raw/arxiv/LATEST` names the version the next step uses. The same request
reuses the latest snapshot, so running the pipeline twice does not download twice; `--force`
collects again.

## Run

With the whole pipeline, from the repository root:

```bash
make pipeline
```

Alone, in its dev image with the code mounted (the course's docker-shell pattern):

```bash
src/data-collector/docker-shell.sh
python -m collector.cli arxiv --categories cs.CL cs.LG --date-from 2024-01-01 --date-to 2024-12-31 --max-results 500
python -m collector.cli references
```

Locally with uv:

```bash
cd src/data-collector
uv sync
uv run python -m collector.cli --data-dir ../../data all --max-results 200
uv run pytest
```

## Settings

| Variable | Meaning | Default |
|---|---|---|
| `DATA_DIR` | where `raw/` is written | `/data` in compose |
| `COLLECT_CATEGORIES` | comma-separated arXiv categories | `cs.CL,cs.LG` |
| `COLLECT_DATE_FROM`, `COLLECT_DATE_TO` | submission date range | 2024 |
| `COLLECT_MAX_RESULTS` | papers per snapshot | `500` |
| `COLLECT_REFERENCES` | also collect citation edges | `true` |
| `S2_API_KEY` | optional Semantic Scholar key, raises the rate limit | unset |

arXiv asks for about three seconds between API requests; the client waits between pages.

Without `S2_API_KEY`, every caller shares Semantic Scholar's anonymous rate limit, and HTTP 429
answers are routine. The client retries a batch six times with exponential backoff (honouring
`Retry-After`, at most a minute apart), then skips it. The snapshot then records the papers it
misses (`papers_failed` in the manifest, the ids in `missing.txt`), and the next run fetches only
those and keeps everything that already arrived, so a few runs converge on a complete snapshot.
A free API key avoids most of this.
