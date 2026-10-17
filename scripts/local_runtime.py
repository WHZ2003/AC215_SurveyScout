"""Compatibility launcher: dispatch core work to Docker, never execute it on the host."""

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    """Preserve component aliases while enforcing container-only execution."""
    if not shutil.which("docker"):
        raise SystemExit("Docker Desktop/Compose v2 is required; native execution is disabled.")
    if len(sys.argv) < 2 or sys.argv[1] not in {"collector", "processor", "api", "mcp"}:
        raise SystemExit("Usage: local_runtime.py {collector|processor|api|mcp} [arguments]")
    component, *arguments = sys.argv[1:]
    service = {
        "collector": "data-collector",
        "processor": "data-processor",
        "api": "api-service",
        "mcp": "mcp-service",
    }[component]
    command = ["docker", "compose", "-f", str(ROOT / "docker-compose.local.yml")]
    if component in {"collector", "processor"}:
        command += ["run", "--rm", "--build", service, *arguments]
    else:
        if arguments:
            raise SystemExit("API/MCP configuration is supplied by Compose, not CLI arguments.")
        command += ["up", "--build", "--detach", service]
    raise SystemExit(subprocess.run(command, cwd=ROOT, check=False).returncode)  # noqa: S603


if __name__ == "__main__":
    main()
