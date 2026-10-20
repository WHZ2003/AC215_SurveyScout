"""Containerized real DeepSeek/MCP smoke test, using only an API child it owns.

Runs three reviews, each capped at one round, one card, five logical LLM calls and
six actual DeepSeek attempts. Never substitute an offline success for a cloud failure.
"""

import json
import os
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:19100"
OUT = Path(os.environ.get("OUTPUT_DIR", ROOT / "docs/evidence")) / os.environ.get(
    "VERIFY_OUTPUT_FILE", "container_memory_verification.json"
)


def wait_run(client: httpx.Client, run_id: str) -> dict:
    """Poll at most four minutes; the run itself also has request limits."""
    for _ in range(120):
        result = client.get(f"{BASE}/api/v1/reviews/{run_id}").json()
        if result["status"] not in {"queued", "running"}:
            return result
        time.sleep(2)
    raise RuntimeError("Verification wait timed out")


def main() -> None:
    """Exercise HTTP lifecycle, real generation, restart and scoped context reuse."""
    if os.environ.get("SURVEYSCOUT_CONTAINER") != "1":
        raise SystemExit(
            "Use docker compose -f docker-compose.local.yml run --rm --build verify-memory"
        )
    evidence = {
        "at": datetime.now(UTC).isoformat(),
        "mode": "real_deepseek_and_mcp",
        "runtime": "container_uv_locked",
        "limits": {
            "runs": 3,
            "max_api_attempts_per_run": int(os.environ.get("VERIFY_MAX_ATTEMPTS", "6")),
        },
        "runs": [],
    }
    child = None
    with (
        tempfile.TemporaryFile(mode="w+", encoding="utf-8") as log,
        httpx.Client(timeout=20) as client,
    ):
        try:
            try:
                client.get(f"{BASE}/health")
            except httpx.TransportError:
                pass
            else:
                raise RuntimeError(
                    "Verification port already responds; refusing to touch its process"
                )

            def start() -> subprocess.Popen:
                env = {
                    **os.environ,
                    "API_PORT": "19100",
                    "LLM_PROVIDER": "deepseek",
                    "RELEVANCE_PROVIDER": "llm",
                    "PYTHONUTF8": "1",
                }
                process = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "uvicorn",
                        "api.service:app",
                        "--host",
                        "127.0.0.1",
                        "--port",
                        "19100",
                    ],
                    env=env,
                    stdout=log,
                    stderr=log,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                )
                for _ in range(40):
                    if process.poll() is not None:
                        raise RuntimeError("Owned verification API exited during startup")
                    try:
                        health = client.get(f"{BASE}/health").json()
                        if health.get("memory_schema") == "memory-v1":
                            evidence["health"] = health
                            return process
                    except httpx.TransportError:
                        pass
                    time.sleep(0.5)
                process.terminate()
                process.wait(timeout=15)
                raise RuntimeError("Owned verification API startup timed out")

            child = start()
            project = "memory-smoke-" + uuid.uuid4().hex[:8]
            config = {
                "question": "How do LongBench and RULER evaluate long-context language models?",
                "project_id": project,
                "max_rounds": 1,
                "max_cards": 1,
                "k_per_query": 3,
                "max_llm_calls": int(os.environ.get("VERIFY_MAX_CALLS", "5")),
                "max_api_attempts": evidence["limits"]["max_api_attempts_per_run"],
                "retrieval": os.environ.get("VERIFY_RETRIEVAL_MODE", "hybrid"),
                "constraints": {
                    "evidence_policy": (
                        "Describe abstract-level evidence only; do not invent full-text results."
                    )
                },
            }
            response = client.post(
                f"{BASE}/api/v1/reviews", json={**config, "input_token_budget": 256}
            )
            response.raise_for_status()
            run_id = response.json()["run_id"]
            blocked = wait_run(client, run_id)
            evidence["overflow"] = {
                "run_id": run_id,
                "status": blocked["status"],
                "api_attempts": blocked["budget"]["api_attempts"],
            }
            if blocked["status"] != "needs_split" or blocked["budget"]["api_attempts"] != 0:
                raise RuntimeError("Budget guard did not stop before the first paid request")
            resumed = client.post(
                f"{BASE}/api/v1/reviews/{run_id}/resume", json={"input_token_budget": 24000}
            )
            resumed.raise_for_status()
            evidence["concurrent_resume_http"] = client.post(
                f"{BASE}/api/v1/reviews/{run_id}/resume", json={}
            ).status_code
            first = wait_run(client, run_id)
            evidence["runs"].append(first)
            if config["retrieval"] == "graph":
                if not first["retrieval_version"]:
                    raise RuntimeError("Graph version was not checkpointed")
                if not first["cards"] or not any(
                    "graph" in card["retrieval_signals"] or "concept" in card["retrieval_signals"]
                    for card in first["cards"]
                ):
                    raise RuntimeError("No accepted card carries actual graph/concept provenance")
            if (
                first["status"] != "done"
                or not first["report"]["sections"]
                or first["report"]["written_by"] != "model"
            ):
                raise RuntimeError("First real DeepSeek report did not complete; see saved state")
            memories = client.get(f"{BASE}/api/v1/projects/{project}/memories").json()
            memory = next(m for m in memories if m["memory_type"] == "constraint")
            evidence["reused_memory"] = memory
            child.terminate()
            child.wait(timeout=20)
            child = start()
            restored = client.get(f"{BASE}/api/v1/reviews/{run_id}").json()
            evidence["restart_preserved_report"] = restored["report"] == first["report"]
            for current_project in (project, project + "-isolated"):
                result = client.post(
                    f"{BASE}/api/v1/reviews",
                    json={**config, "project_id": current_project, "constraints": {}},
                )
                result.raise_for_status()
                state = wait_run(client, result.json()["run_id"])
                evidence["runs"].append(state)
                bundles = client.get(f"{BASE}/api/v1/reviews/{state['run_id']}/contexts").json()
                evidence.setdefault("context_selections", []).append(
                    {"run_id": state["run_id"], "project_id": current_project, "contexts": bundles}
                )
                if state["status"] != "done" or state["report"]["written_by"] != "model":
                    raise RuntimeError("A real follow-up run failed; see saved state")
                used = any(memory["memory_id"] in b["memory_ids"] for b in bundles)
                if used != (current_project == project):
                    raise RuntimeError("Memory isolation/reuse assertion failed")
            evidence["result"] = "passed"
        except Exception as error:
            evidence["result"] = "failed"
            evidence["failure"] = (
                f"{type(error).__name__}: inspect recorded states and safe server logs"
            )
        finally:
            if child is not None and child.poll() is None:
                child.terminate()
                child.wait(timeout=20)
            OUT.parent.mkdir(parents=True, exist_ok=True)
            OUT.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "result": evidence["result"],
                "runs": [
                    {
                        "id": r["run_id"],
                        "status": r["status"],
                        "budget": r["budget"],
                        "error": r["error"],
                    }
                    for r in evidence["runs"]
                ],
                "artifact": str(OUT),
            },
            indent=2,
        )
    )
    if evidence["result"] != "passed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
