"""Run one SurveyScout component natively with SQLite and persistent local Chroma."""

import os
import runpy
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]


def configure() -> None:
    """Load private settings without printing them, then select native storage paths."""
    load_dotenv(ROOT / ".env")
    for service in ("data-collector", "data-processor", "mcp-service", "api-service"):
        sys.path.insert(0, str(ROOT / "src" / service))
    data = ROOT / "data"
    os.environ["DATA_DIR"] = str(data)
    os.environ["DATABASE_URL"] = f"sqlite:///{(data / 'library.sqlite').as_posix()}"
    os.environ["CHROMA_HOST"] = ""
    os.environ["MCP_URL"] = "http://127.0.0.1:8080/mcp"
    os.environ["ANONYMIZED_TELEMETRY"] = "False"
    os.environ.setdefault("PYTHONUTF8", "1")


def main() -> None:
    """Run collector, processor, MCP, or API using the same source as the containers."""
    configure()
    component, *args = sys.argv[1:]
    if component == "api":
        import uvicorn

        uvicorn.run("api.service:app", host="127.0.0.1", port=9000)
        return
    if component == "mcp":
        from mcp_server.server import mcp

        mcp.run(transport="http", host="127.0.0.1", port=8080, show_banner=False)
        return
    modules = {
        "collector": "collector.cli",
        "processor": "processor.cli",
    }
    sys.argv = [modules[component], *args]
    runpy.run_module(modules[component], run_name="__main__")


if __name__ == "__main__":
    main()
