from types import SimpleNamespace

import pytest

from mcp_server import experiment
from mcp_server.library import LibraryNotReadyError
from surveyscout_common.qwen import DualVector
from surveyscout_common.retrieval import Filter


def test_baseline_default_never_initializes_qwen(library, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("Baseline must not open an experiment")

    monkeypatch.setattr(experiment, "ExperimentSearch", forbidden)
    monkeypatch.setenv("SURVEYSCOUT_ALLOW_PAID_EMBEDDINGS", "true")
    monkeypatch.setenv("RETRIEVAL_EXPERIMENT_DIR", "unused")
    expected = library.hybrid_search("retrieval", k=2)
    expected = [{**h, "signals": h["found_by"], "retrieval_mode": "hybrid"} for h in expected]
    assert library.retrieve("retrieval", k=2) == expected
    assert library.retrieve("retrieval", k=2, profile="baseline") == expected


def test_optional_profile_dispatch_and_bundle_loaded_once(library, monkeypatch, tmp_path):
    seen = []

    class Search:
        def __init__(self, *args):
            seen.append(args)

        def search(self, *args):
            return args

    monkeypatch.setattr(experiment, "ExperimentSearch", Search)
    monkeypatch.setenv("RETRIEVAL_EXPERIMENT_DIR", str(tmp_path))
    monkeypatch.setenv("RETRIEVAL_CACHE_DIR", str(tmp_path / "cache"))
    args = dict(
        profile="H4", cutoff_date="2023-01-01", excluded_ids=["survey"], k=3, candidate_depth=100
    )
    result = library.retrieve("retrieval", **args)
    assert result[1] == "H4" and result[2].excluded == frozenset({"survey"})
    assert library.retrieve("retrieval", **args) == result and len(seen) == 1
    with pytest.raises(ValueError, match="mode=hybrid"):
        library.retrieve("q", profile="H4", mode="semantic")
    with pytest.raises(ValueError, match="mode=hybrid"):
        library.retrieve("q", profile="H4", expand_citations=True)
    with pytest.raises(ValueError, match="Strict date"):
        library.retrieve("q", cutoff_date="2023-01-01")
    monkeypatch.delenv("RETRIEVAL_EXPERIMENT_DIR")
    with pytest.raises(LibraryNotReadyError, match="separate experiment"):
        library.retrieve("q", profile="H4")


def test_only_required_query_encoders_called_and_network_disabled(monkeypatch, tmp_path):
    calls = []

    class Engine:
        def search(self, query, profile, filters, mini, qwen, k, depth):
            calls.append((profile, mini, qwen))
            return [{"arxiv_id": "a"}]

    monkeypatch.delenv("SURVEYSCOUT_ALLOW_PAID_EMBEDDINGS", raising=False)
    monkeypatch.setattr(experiment, "load_bundle", lambda _: (Engine(), {"version_id": "test"}))

    def client(manifest, folder, allow_network):
        assert allow_network is False
        return SimpleNamespace(embed=lambda texts, kind: [DualVector([1], {2: 1})])

    monkeypatch.setattr(experiment, "bundle_qwen", client)
    search = experiment.ExperimentSearch(tmp_path, tmp_path)
    search.mini = SimpleNamespace(embed_query=lambda _: [1])
    for profile, mini, qwen in [
        ("S1", False, False),
        ("S2", True, False),
        ("S3", False, True),
        ("H4", False, True),
        ("H3", True, True),
    ]:
        hit = search.search("q", profile, Filter(), 1, 10)[0]
        assert (calls[-1][1] is not None) == mini
        assert (calls[-1][2] is not None) == qwen
        assert hit["index_version"] == "test" and hit["retrieval_mode"] == profile
    for profile, depth in [("unknown", 10), ("S1", 0)]:
        with pytest.raises(ValueError):
            search.search("q", profile, Filter(), 1, depth)
