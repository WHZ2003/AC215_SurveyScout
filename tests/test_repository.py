"""Checks that the pieces of the repository agree with each other: compose, Dockerfiles, locks."""

import re
import tomllib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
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
    for name, service in COMPOSE["services"].items():
        build = service.get("build")
        if not build:
            continue
        context = ROOT / build["context"]
        assert context.is_dir(), name
        assert (context / build.get("dockerfile", "Dockerfile")).is_file(), name


def test_chroma_server_matches_the_locked_client():
    image = COMPOSE["services"]["chromadb"]["image"]
    server = image.split(":")[1]
    assert locked_version("data-processor", "chromadb") == server
    assert locked_version("mcp-service", "chromadb") == server


def test_dockerfiles_pin_one_uv_version():
    pins = set()
    for dockerfile in (ROOT / "src").glob("*/Dockerfile"):
        pins |= set(re.findall(r"ghcr\.io/astral-sh/uv:([\d.]+)", dockerfile.read_text()))
    assert len(pins) == 1, pins


def test_env_example_documents_every_compose_variable():
    lines = (ROOT / "docker-compose.yml").read_text().splitlines()
    code = "\n".join(line.split(" #")[0] for line in lines if not line.lstrip().startswith("#"))
    variables = set(re.findall(r"\$\{([A-Z0-9_]+)", code))
    documented = set(re.findall(r"^([A-Z0-9_]+)=", (ROOT / ".env.example").read_text(), re.M))
    assert variables <= documented, variables - documented


def test_published_ports_are_bound_to_localhost():
    for name, service in COMPOSE["services"].items():
        for port in service.get("ports", []):
            assert port.startswith("127.0.0.1:"), f"{name} publishes {port} on every interface"


def test_secrets_are_never_in_the_repository():
    tracked_like = [p for p in ROOT.rglob("*service-account*.json") if ".venv" not in p.parts]
    assert tracked_like == []
