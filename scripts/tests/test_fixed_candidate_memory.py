"""The controlled experiment must freeze sources without modifying seed artifacts."""

import asyncio
import importlib
import json
from pathlib import Path


def test_prepare_preserves_seeds_and_freezes_union(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    monkeypatch.setenv("SURVEYSCOUT_BENCHMARK_MCP_URL", "http://fake/mcp")
    module = importlib.import_module("fixed_candidate_memory")
    previous, output = tmp_path / "previous", tmp_path / "output"
    before = {}
    for topic in module.CASES:
        block = previous / f"r1-{topic}"
        for mode, ids in [("off", ["p1"]), ("improved", ["p2"])]:
            path = block / mode / "run.json"
            path.parent.mkdir(parents=True)
            path.write_text(
                json.dumps(
                    {
                        "seen": ids,
                        "question_expansion": {},
                        "subtopics": [
                            {
                                "id": "s1",
                                "name": "Evaluation",
                                "description": "",
                                "answers_aspect": "a1",
                                "answer_goal": "Assess",
                                "priority": "core",
                            }
                        ],
                    }
                )
            )
        seed = block / "seed/run.json"
        seed.parent.mkdir()
        seed.write_text(json.dumps({"cards": [{"arxiv_id": "seed-only"}]}))
        seed.with_name("memory.sqlite").write_bytes(b"unchanged seed database")
        before[seed] = seed.read_bytes()

    class Client:
        def __init__(self, url):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def call(self, name, arguments):
            if name == "library_stats":
                return {"papers": 500, "source_version": "fixed"}
            return "# Paper\n\n## Abstract\n\nComplete evidence at the end."

    monkeypatch.setattr(module, "MCPLibraryClient", Client)
    manifest = asyncio.run(module.prepare(previous, output))
    assert json.loads((output / "manifest.json").read_text()) == manifest
    assert all(path.read_bytes() == data for path, data in before.items())
    for topic in module.CASES:
        assert set(manifest["candidates"][topic]) == {"p1", "p2"}
        library = module.FrozenLibrary(manifest, topic)
        first = asyncio.run(library.call("search_papers", {"query": "first"}))
        second = asyncio.run(library.call("search_papers", {"query": "different"}))
        assert first == second
    assert "seed-only" in manifest["entries"]
    assert asyncio.run(module.prepare(previous, output)) == manifest
