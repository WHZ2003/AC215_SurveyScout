# data-versioning

DVC in a container, with the data in a Google Cloud Storage bucket, following the course's
data-versioning tutorial. The full workflow and the meaning of each version id is in
[docs/data_versioning.md](../../docs/data_versioning.md).

```bash
cd src/data-versioning
sh docker-shell.sh          # a shell with dvc, the repo at /repo, the key at /secrets
dvc add data/raw data/library data/processed
git add data/*.dvc data/.gitignore
git commit -m "Dataset v1: 500 cs.CL/cs.LG papers from 2024"
git tag -a dataset_v1 -m "arxiv-20261011-..."
dvc push                    # uploads the data to gs://<bucket>/dvc_store
```

Another machine gets the same data with `git checkout dataset_v1 && dvc pull`.
