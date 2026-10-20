"""Verify HTTP retrieval modes and all eight MCP tools against the real local corpus."""

# ruff: noqa: S101 -- this file is an executable integration test.

import asyncio
import json
import os
from datetime import UTC, datetime
from pathlib import Path

import httpx
from fastmcp import Client

ROOT = Path(__file__).resolve().parents[1]
API = os.environ.get("API_BASE_URL", "http://api-service:9000")
MCP = os.environ.get("MCP_URL", "http://mcp-service:8080/mcp")


async def main() -> None:
    """Assert live retrieval/tool behavior and save non-secret evidence."""
    if os.environ.get("SURVEYSCOUT_CONTAINER") != "1":
        raise SystemExit(
            "Use docker compose -f docker-compose.local.yml run --rm --build verify-retrieval"
        )
    evidence = {"checked_at": datetime.now(UTC).isoformat(), "mode": "container-sqlite-chroma"}
    async with httpx.AsyncClient(timeout=90) as http:
        for name, url in {
            "frontend": os.environ.get("FRONTEND_URL", "http://frontend-app:3000"),
            "api": f"{API}/health",
            "mcp": MCP.removesuffix("/mcp") + "/health",
        }.items():
            response = await http.get(url)
            response.raise_for_status()
            evidence[name] = response.status_code
        status = await http.get(f"{API}/api/v1/status")
        status.raise_for_status()
        evidence["status"] = status.json()
        query = {"query": "retrieval augmented generation for knowledge intensive NLP", "k": 5}
        response = await http.post(f"{API}/api/v1/search", json=query)
        response.raise_for_status()
        search = response.json()
        assert any(r["arxiv_id"] == "2005.11401" for r in search["results"])
        assert "[2005.11401]" in search["context"]
        evidence["rag_request"] = query
        evidence["rag_response"] = search
        evidence["retrieval_modes"] = {}
        for mode in ["semantic", "keyword", "hybrid", "graph", "vector"]:
            response = await http.post(f"{API}/api/v1/search", json={**query, "mode": mode})
            response.raise_for_status()
            hits = response.json()["results"]
            assert hits and len({h["arxiv_id"] for h in hits}) == len(hits)
            assert all(
                h["retrieval_mode"] == ("semantic" if mode == "vector" else mode) for h in hits
            )
            evidence["retrieval_modes"][mode] = hits
        assert evidence["retrieval_modes"]["vector"] == evidence["retrieval_modes"]["semantic"]
        assert any("graph" in h["signals"] for h in evidence["retrieval_modes"]["graph"])

    async with Client(MCP) as mcp:
        names = {tool.name for tool in await mcp.list_tools()}
        calls = {
            "search_papers": {"query": "long context evaluation benchmark", "k": 5},
            "grep_papers": {"pattern": "RULER", "k": 5},
            "read_paper": {"arxiv_id": "2005.11401"},
            "filter_papers": {"author": "Lewis", "year_max": 2020, "k": 10},
            "get_neighbors": {"arxiv_id": "2005.11401", "relation": "cites", "k": 100},
            "library_stats": {},
            "graph_search": {"query": "long context evaluation benchmark", "k": 5},
            "list_communities": {},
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
    output = Path(os.environ.get("OUTPUT_DIR", ROOT / "docs/evidence")) / os.environ.get(
        "VERIFY_OUTPUT_FILE", "container_retrieval_verification.json"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(evidence, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"PASS HTTP retrieval modes + frontend + eight MCP tools. Evidence: {output}")


if __name__ == "__main__":
    asyncio.run(main())
