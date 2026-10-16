"""Verify the running HTTP API and all six MCP tools against the real local corpus."""

# ruff: noqa: S101 -- this file is an executable integration test.

import asyncio
import json
from datetime import UTC, datetime

import httpx
from fastmcp import Client
from local_runtime import ROOT


async def main() -> None:
    """Assert live retrieval/tool behavior and save non-secret evidence."""
    evidence = {"checked_at": datetime.now(UTC).isoformat(), "mode": "native-sqlite-chroma"}
    async with httpx.AsyncClient(timeout=90) as http:
        for name, url in {
            "frontend": "http://127.0.0.1:3000",
            "api": "http://127.0.0.1:9000/health",
            "mcp": "http://127.0.0.1:8080/health",
        }.items():
            response = await http.get(url)
            response.raise_for_status()
            evidence[name] = response.status_code
        status = await http.get("http://127.0.0.1:9000/api/v1/status")
        status.raise_for_status()
        evidence["status"] = status.json()
        query = {"query": "retrieval augmented generation for knowledge intensive NLP", "k": 5}
        response = await http.post("http://127.0.0.1:9000/api/v1/search", json=query)
        response.raise_for_status()
        search = response.json()
        assert any(r["arxiv_id"] == "2005.11401" for r in search["results"])
        assert "[2005.11401]" in search["context"]
        evidence["rag_request"] = query
        evidence["rag_response"] = search

    async with Client("http://127.0.0.1:8080/mcp") as mcp:
        names = {tool.name for tool in await mcp.list_tools()}
        calls = {
            "search_papers": {"query": "long context evaluation benchmark", "k": 5},
            "grep_papers": {"pattern": "RULER", "k": 5},
            "read_paper": {"arxiv_id": "2005.11401"},
            "filter_papers": {"author": "Lewis", "year_max": 2020, "k": 10},
            "get_neighbors": {"arxiv_id": "2005.11401", "relation": "cites", "k": 100},
            "library_stats": {},
        }
        assert set(calls) <= names
        outputs = {}
        for name, arguments in calls.items():
            result = await mcp.call_tool(name, arguments)
            assert not result.is_error, name
            assert result.data, f"Empty result: {name}"
            outputs[name] = result.data
            print(f"PASS {name}", flush=True)
        assert any(p["arxiv_id"] == "2404.06654" for p in outputs["grep_papers"])
        assert "## Abstract" in outputs["read_paper"]
        assert all(p["year"] <= 2020 for p in outputs["filter_papers"])
        assert outputs["library_stats"]["papers"] == 15
        evidence["mcp_tools"] = outputs
    output = ROOT / "docs/evidence/local_verification.json"
    output.write_text(json.dumps(evidence, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"PASS HTTP RAG + frontend + six MCP tools. Evidence: {output}")


if __name__ == "__main__":
    asyncio.run(main())
