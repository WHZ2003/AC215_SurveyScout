"""DashScope dual embeddings with explicit network opt-in and content-addressed caching."""

import http.client
import json
import math
import os
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

from surveyscout_common.manifest import stable_hash

TextType = Literal["query", "document"]
Transport = Callable[[dict[str, Any]], dict[str, Any]]
DIMENSIONS = {64, 128, 256, 512, 768, 1024, 1536, 2048}


@dataclass(frozen=True)
class DualVector:
    """One text's dense vector and vocabulary-indexed sparse weights."""

    dense: list[float]
    sparse: dict[int, float]

    @classmethod
    def parse(cls, dense: list, sparse: dict, dimension: int) -> "DualVector":
        """Reject incomplete, non-finite or invalid model/cache responses."""
        if len(dense) != dimension or any(
            isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
            for v in dense
        ):
            raise ValueError("Invalid dense embedding dimension or values")
        if not any(dense):
            raise ValueError("Zero dense embedding")
        weights = {}
        for key, value in sparse.items():
            index = int(key)
            if str(index) != str(key) or index < 0 or index >= 2**31:
                raise ValueError("Invalid sparse vocabulary index")
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError("Invalid sparse weight")
            if not math.isfinite(value) or value < 0:
                raise ValueError("Invalid sparse weight")
            if value:
                weights[index] = float(value)
        return cls([float(v) for v in dense], weights)


class QwenEmbedder:
    """Generate both routes once; cache-only unless network access is explicitly enabled."""

    model = "text-embedding-v4"

    def __init__(
        self,
        cache: Path,
        dimension: int = 1024,
        endpoint: str = "https://dashscope-intl.aliyuncs.com/api/v1/services/embeddings/text-embedding/text-embedding",
        api_key: str | None = None,
        allow_network: bool = False,
        instruct: str | None = None,
        transport: Transport | None = None,
    ) -> None:
        """Configure a region-specific native endpoint; injected transports are for tests."""
        if dimension not in DIMENSIONS:
            raise ValueError("Unsupported Qwen dimension")
        parsed = urlparse(endpoint)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("Qwen endpoint must be HTTPS without credentials")
        self.cache, self.dimension, self.endpoint = Path(cache), dimension, endpoint
        self.api_key, self.allow_network = api_key, allow_network
        self.instruct, self.transport = instruct, transport
        self.name = f"qwen-v4-{dimension}"

    @property
    def identity(self) -> dict:
        """The full generation contract, excluding credentials and cache location."""
        return {
            "model": self.model,
            "dimension": self.dimension,
            "endpoint": self.endpoint,
            "instruct": self.instruct,
            "output_type": "dense&sparse",
            "cache_schema": 1,
        }

    @classmethod
    def from_env(cls, cache: Path, **overrides: Any) -> "QwenEmbedder":  # noqa: ANN401
        """Read credentials only for explicit Qwen use, never for the default baseline."""
        options = {
            "dimension": int(os.getenv("QWEN_DIMENSION", "1024")),
            "api_key": os.getenv("DASHSCOPE_API_KEY"),
            "allow_network": os.getenv("SURVEYSCOUT_ALLOW_PAID_EMBEDDINGS", "false") == "true",
        }
        if os.getenv("QWEN_EMBEDDING_ENDPOINT"):
            options["endpoint"] = os.environ["QWEN_EMBEDDING_ENDPOINT"]
        return cls(cache, **(options | overrides))

    def _post(self, payload: dict) -> dict:
        if not self.allow_network:
            raise RuntimeError("Qwen cache miss: paid API access is disabled")
        if not self.api_key:
            raise RuntimeError("DASHSCOPE_API_KEY is required for Qwen API access")
        request = urllib.request.Request(  # noqa: S310 — HTTPS validated at construction
            self.endpoint,
            data=json.dumps(payload).encode(),
            method="POST",
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
        )
        for attempt in range(4):
            try:
                # HTTPS was checked in __init__; disallow redirects that could forward the key.
                opener = urllib.request.build_opener(_NoRedirect())
                with opener.open(request, timeout=60) as response:
                    return json.load(response)
            except urllib.error.HTTPError as error:
                if error.code != 429 and error.code < 500:
                    raise RuntimeError(f"Qwen API HTTP {error.code}") from None
                try:
                    delay = float(error.headers.get("Retry-After", 2**attempt))
                except ValueError:
                    delay = 2**attempt
                if attempt == 3 or not math.isfinite(delay) or delay > 60:
                    raise RuntimeError(
                        "Qwen API retry limit; completed cache entries retained"
                    ) from None
                time.sleep(max(0, delay))
            except (
                urllib.error.URLError,
                http.client.HTTPException,
                TimeoutError,
                ConnectionError,
                json.JSONDecodeError,
            ):
                if attempt == 3:
                    raise RuntimeError("Qwen API network failure; cache retained") from None
                time.sleep(2**attempt)
        raise RuntimeError("Qwen API unavailable")  # pragma: no cover

    def embed(self, texts: Sequence[str], text_type: TextType) -> list[DualVector]:
        """Batch up to ten texts, validate the whole response, then atomically cache each text."""
        if text_type not in {"document", "query"} or any(not t.strip() for t in texts):
            raise ValueError("Expected nonempty texts and query/document text_type")
        keys = [stable_hash({**self.identity, "text_type": text_type, "text": t}) for t in texts]
        found, missing = {}, {}
        for key, text in zip(keys, texts, strict=True):
            path = self.cache / f"{key}.json"
            if path.exists():
                entry = json.loads(path.read_text(encoding="utf-8"))
                if entry.get("key") != key or entry.get("sha256") != stable_hash(entry["vector"]):
                    raise ValueError("Qwen cache checksum mismatch")
                found[key] = DualVector.parse(**entry["vector"], dimension=self.dimension)
            else:
                missing[key] = text
        pending = list(missing)
        for start in range(0, len(pending), 10):
            batch = pending[start : start + 10]
            parameters = {
                "dimension": self.dimension,
                "output_type": "dense&sparse",
                "text_type": text_type,
            }
            if text_type == "query" and self.instruct:
                parameters["instruct"] = self.instruct
            payload = {
                "model": self.model,
                "input": {"texts": [missing[k] for k in batch]},
                "parameters": parameters,
            }
            response = (self.transport or self._post)(payload)
            rows = response.get("output", {}).get("embeddings", [])
            positions = [r.get("text_index", r.get("index")) for r in rows]
            if (
                len(rows) != len(batch)
                or any(type(i) is not int for i in positions)
                or sorted(positions) != list(range(len(batch)))
            ):
                raise ValueError("Qwen response missing or duplicating text indices")
            vectors = {}
            for row in rows:
                sparse = row["sparse_embedding"]
                if len({r["index"] for r in sparse}) != len(sparse):
                    raise ValueError("Duplicate sparse vocabulary index")
                vectors[batch[row.get("text_index", row.get("index"))]] = DualVector.parse(
                    row["embedding"],
                    {r["index"]: r["value"] for r in sparse},
                    self.dimension,
                )
            self.cache.mkdir(parents=True, exist_ok=True)
            for key, vector in vectors.items():
                record = asdict(vector)
                record["sparse"] = {str(k): v for k, v in vector.sparse.items()}
                entry = {
                    "key": key,
                    "identity": self.identity,
                    "text_type": text_type,
                    "vector": record,
                    "sha256": stable_hash(record),
                    "request_id": response.get("request_id"),
                    "batch_usage": response.get("usage"),
                    "cached_at": datetime.now(UTC).isoformat(),
                }
                path = self.cache / f"{key}.json"
                temporary = path.with_suffix(".tmp")
                temporary.write_text(json.dumps(entry, ensure_ascii=False), encoding="utf-8")
                temporary.replace(path)
                found[key] = vector
        return [found[key] for key in keys]

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        """Compatibility with dense-only callers; sparse outputs stay in the cache."""
        return [v.dense for v in self.embed(texts, "document")]

    def embed_query(self, text: str) -> list[float]:
        """Embed a query using the query-specific generation contract."""
        return self.embed([text], "query")[0].dense


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        req: object,
        fp: object,
        code: int,
        msg: str,
        headers: object,
        newurl: str,
    ) -> None:
        return None
