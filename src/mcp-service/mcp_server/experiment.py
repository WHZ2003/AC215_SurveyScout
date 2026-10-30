"""Optional exact retrieval profiles; never loaded by default BM25/MiniLM searches."""

import os
from pathlib import Path

from surveyscout_common.experiment import DenseCache, bundle_qwen, load_bundle
from surveyscout_common.retrieval import PROFILES, Filter


class ExperimentSearch:
    """Bind an immutable experiment bundle and cache-only query encoders."""

    def __init__(self, bundle: Path, cache: Path) -> None:
        """Validate the bundle before serving any experiment query."""
        self.engine, self.manifest = load_bundle(bundle)
        self.mini = DenseCache(cache / "minilm")
        self.qwen = bundle_qwen(
            self.manifest,
            cache / "qwen",
            allow_network=os.getenv("SURVEYSCOUT_ALLOW_PAID_EMBEDDINGS", "false") == "true",
        )

    def search(self, query: str, profile: str, filters: Filter, k: int, depth: int) -> list[dict]:
        """Do not request query vectors for routes that are absent from this profile."""
        if profile not in PROFILES or depth < k:
            raise ValueError("Unknown experiment profile or depth smaller than k")
        routes = PROFILES[profile]
        mini = self.mini.embed_query(query) if "minilm" in routes else None
        qwen = (
            self.qwen.embed([query], "query")[0]
            if any(r.startswith("qwen_") for r in routes)
            else None
        )
        hits = self.engine.search(query, profile, filters, mini, qwen, k, depth)
        for hit in hits:
            hit["index_version"] = self.manifest["version_id"]
            hit["retrieval_mode"] = profile
        return hits
