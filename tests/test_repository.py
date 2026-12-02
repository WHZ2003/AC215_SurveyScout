"""Checks that the pieces of the repository agree with each other: compose, Dockerfiles, locks."""

import hashlib
import json
import re
import tomllib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
PYTHON_SERVICES = [
    "common",
    "data-collector",
    "data-processor",
    "mcp-service",
    "api-service",
    "card-service",
    "model-deploy",
    "model-training",
    "ml-workflow",
]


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
    lines = (ROOT / "docker-compose.yml").read_text().splitlines()
    code = "\n".join(line.split(" #")[0] for line in lines if not line.lstrip().startswith("#"))
    variables = set(re.findall(r"\$\{([A-Z0-9_]+)", code))
    documented = set(re.findall(r"^([A-Z0-9_]+)=", (ROOT / ".env.example").read_text(), re.M))
    assert variables <= documented, variables - documented


def test_published_ports_are_bound_to_localhost():
    for name, service in COMPOSE["services"].items():
        for port in service.get("ports", []):
            assert port.startswith("127.0.0.1:"), f"{name} publishes {port} on every interface"


def test_collected_data_and_indexes_survive_a_restart():
    # The pipeline collects once: later runs find the snapshots in ./data and reuse them
    services = COMPOSE["services"]
    for name in ["data-collector", "data-processor"]:
        assert "./data:/data" in services[name]["volumes"], name
    assert "./data:/data:ro" in services["mcp-service"]["volumes"]
    assert any(v.startswith("postgres_data:") for v in services["postgres"]["volumes"])
    assert any(v.startswith("chroma_data:") for v in services["chromadb"]["volumes"])
    for name, service in services.items():
        assert not any("docker.sock" in v for v in service.get("volumes", [])), name
        assert not any(".env" in v for v in service.get("volumes", [])), name


def test_root_build_excludes_credentials_host_environments_and_runtime_data():
    ignored = set((ROOT / ".dockerignore").read_text().splitlines())
    assert {".env", ".env.*", ".local", ".venv", "data", ".git", "**/node_modules"} <= ignored
    assert COMPOSE["services"]["api-service"]["build"] == {"context": "./src/api-service"}
    for module in [
        "api/storage.py",
        "api/memory.py",
        "api/harness/context.py",
        "api/harness/workflow.py",
    ]:
        assert (ROOT / "src/api-service" / module).is_file()


def stages(dockerfile: Path) -> dict[str, str]:
    """The text of each named stage of a Dockerfile, in order."""
    parts = re.split(r"(?m)^FROM ", dockerfile.read_text())[1:]
    return {re.match(r"\S+ AS (\S+)", part).group(1): part for part in parts}


def test_python_images_build_with_uv_and_ship_without_it():
    """L04 multi-stage builds and L09's two images from one lockfile, for every Python service."""
    for service in ["data-collector", "data-processor", "mcp-service", "api-service"]:
        named = stages(ROOT / "src" / service / "Dockerfile")
        assert list(named)[-3:] == ["build", "dev", "run"], service  # run is the default target
        build, run = named["build"], named["run"]
        # dependencies from the lockfile first, the code after: a code edit keeps the cached layer
        assert build.index("uv sync --locked --no-dev --no-install-project") < build.index(
            f"COPY {'.' if service == 'api-service' else service} ./"
        ), service
        assert "uv" not in re.findall(r"(?m)^COPY --from=(\S+)", run), service
        assert "COPY --from=build /opt/venv /opt/venv" in run, service
        assert "USER 1000:1000" in run, service  # never root (L02)


def test_secrets_are_never_in_the_repository():
    tracked_like = [p for p in ROOT.rglob("*service-account*.json") if ".venv" not in p.parts]
    assert tracked_like == []


def test_system_test_snapshot_matches_what_the_ci_collector_asks_for():
    """The collector reuses a snapshot only when its parameters are equal; otherwise CI would
    go back to fetching from arXiv without saying so."""
    fixtures = ROOT / "tests/system/fixtures/raw/arxiv"
    folder = fixtures / (fixtures / "LATEST").read_text().strip()
    manifest = json.loads((folder / "manifest.json").read_text())
    papers = folder / "papers.jsonl"
    assert hashlib.sha256(papers.read_bytes()).hexdigest() == manifest["files"]["papers.jsonl"]
    assert len(papers.read_text().splitlines()) == manifest["counts"]["papers"]

    ci = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())
    job = ci["jobs"]["system"]
    assert any("tests/system/fixtures/raw/arxiv" in step.get("run", "") for step in job["steps"])

    def setting(name: str) -> str:  # the job's value, else the default in docker-compose.yml
        declared = COMPOSE["services"]["data-collector"]["environment"][name]
        default = re.fullmatch(r"\$\{" + name + r":-(.*)\}", declared).group(1)
        return job["env"].get(name, default)

    assert manifest["params"] == {
        "source": "arxiv-api",
        "categories": sorted(setting("COLLECT_CATEGORIES").split(",")),
        "date_from": setting("COLLECT_DATE_FROM"),
        "date_to": setting("COLLECT_DATE_TO"),
        "max_results": int(setting("COLLECT_MAX_RESULTS")),
    }
