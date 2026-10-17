"""Checks that the pieces of the repository agree with each other: compose, Dockerfiles, locks."""

import re
import tomllib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
LOCAL = yaml.safe_load((ROOT / "docker-compose.local.yml").read_text())
PYTHON_SERVICES = ["common", "data-collector", "data-processor", "mcp-service", "api-service"]


def locked_version(service: str, package: str) -> str:
    lock = tomllib.loads((ROOT / "src" / service / "uv.lock").read_text())
    return next(p["version"] for p in lock["package"] if p["name"] == package)


def test_every_python_service_has_its_own_project_lock_readme_and_tests():
    for service in PYTHON_SERVICES:
        folder = ROOT / "src" / service
        for name in ("pyproject.toml", "uv.lock", "README.md"):
            assert (folder / name).is_file(), f"{service} misses {name}"
        assert any((folder / "tests").glob("test_*.py")), f"{service} has no tests"


def test_every_container_service_has_a_dockerfile():
    for service in [
        "data-collector",
        "data-processor",
        "mcp-service",
        "api-service",
        "frontend-app",
        "data-versioning",
    ]:
        assert (ROOT / "src" / service / "Dockerfile").is_file()


def test_compose_build_contexts_and_dockerfiles_exist():
    for compose in [COMPOSE, LOCAL]:
        for name, service in compose["services"].items():
            build = service.get("build")
            if not build:
                continue
            context = ROOT / build["context"]
            assert context.is_dir(), name
            dockerfile = context / build.get("dockerfile", "Dockerfile")
            assert dockerfile.is_file(), name
            if "target" in build:
                assert re.search(rf"(?im)^FROM .+ AS {build['target']}$", dockerfile.read_text())


def test_chroma_server_matches_the_locked_client():
    image = COMPOSE["services"]["chromadb"]["image"]
    server = image.split(":")[1]
    assert locked_version("data-processor", "chromadb") == server
    assert locked_version("mcp-service", "chromadb") == server


def test_dockerfiles_pin_one_uv_version():
    pins = set()
    for dockerfile in [*(ROOT / "src").glob("*/Dockerfile"), ROOT / "Dockerfile.checks"]:
        pins |= set(re.findall(r"ghcr\.io/astral-sh/uv:([\d.]+)", dockerfile.read_text()))
    assert len(pins) == 1, pins


def test_env_example_documents_every_compose_variable():
    lines = "\n".join(
        (ROOT / name).read_text() for name in ["docker-compose.yml", "docker-compose.local.yml"]
    ).splitlines()
    code = "\n".join(line.split(" #")[0] for line in lines if not line.lstrip().startswith("#"))
    variables = set(re.findall(r"\$\{([A-Z0-9_]+)", code))
    documented = set(re.findall(r"^([A-Z0-9_]+)=", (ROOT / ".env.example").read_text(), re.M))
    assert variables <= documented, variables - documented


def test_published_ports_are_bound_to_localhost():
    for compose in [COMPOSE, LOCAL]:
        for name, service in compose["services"].items():
            for port in service.get("ports", []):
                assert port.startswith("127.0.0.1:"), f"{name} publishes {port} on every interface"


def test_local_core_and_verification_share_locked_container_environments():
    services = LOCAL["services"]
    for name in ["mcp-service", "data-collector", "data-processor", "api-service", "verify-memory"]:
        build = services[name]["build"]
        text = (ROOT / build["context"] / build.get("dockerfile", "Dockerfile")).read_text()
        assert "uv sync --locked" in text
        assert "UV_PROJECT_ENVIRONMENT=/opt/venv" in text
        assert "pip install" not in text and "python -m venv" not in text
    assert services["verify-memory"]["build"]["target"] == "verification"
    assert services["api-service"]["build"]["target"] == "runtime"
    assert "profiles" not in services["api-service"]
    assert services["verify-memory"]["profiles"] == ["verify"]  # paid test never runs on up
    assert not services["verify-memory"].get("ports")  # child API stays private
    assert services["verify-memory"]["environment"]["MCP_URL"] == "http://mcp-service:8080/mcp"


def test_local_container_restart_retains_existing_state_and_corpus():
    for name in ["api-service", "mcp-service", "data-processor", "verify-memory"]:
        service = LOCAL["services"][name]
        assert "./data:/data" in service["volumes"]
        key = "MEMORY_DATABASE_URL" if name in {"api-service", "verify-memory"} else "DATABASE_URL"
        assert service["environment"][key] == "sqlite:////data/library.sqlite"
    assert LOCAL["services"]["mcp-service"]["environment"]["CHROMA_HOST"] == ""
    for name, service in LOCAL["services"].items():
        assert not any("docker.sock" in v for v in service.get("volumes", [])), name
        assert not any(".env" in v for v in service.get("volumes", [])), name


def test_root_build_excludes_credentials_host_environments_and_runtime_data():
    ignored = set((ROOT / ".dockerignore").read_text().splitlines())
    assert {".env", ".env.*", ".local", ".venv", "data", ".git", "**/node_modules"} <= ignored
    text = (ROOT / "src/api-service/Dockerfile").read_text()
    assert "COPY --chown=app:app src/api-service/ ./" in text
    for module in [
        "api/storage.py",
        "api/memory.py",
        "api/harness/context.py",
        "api/harness/workflow.py",
    ]:
        assert (ROOT / "src/api-service" / module).is_file()


def test_secrets_are_never_in_the_repository():
    tracked_like = [p for p in ROOT.rglob("*service-account*.json") if ".venv" not in p.parts]
    assert tracked_like == []
