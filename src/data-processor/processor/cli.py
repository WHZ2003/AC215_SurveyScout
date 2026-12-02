"""Command line of the data processor. Run `python -m processor.cli help` for the commands.

    build-library   raw snapshots -> library/papers/*.md and library/manifest.json
    cards           write missing paper cards (heuristic, openai, deepseek, service, or none)
    index-db        library -> PostgreSQL tables (papers, authors, categories, citations, cards)
    chunk           library -> processed/chunks-<method>.jsonl
    embed           chunks -> processed/embeddings-<method>-<embedder>.jsonl
    load            embeddings -> a Chroma collection, recorded in processed/index.json
    graph           chunks -> concepts -> the graph index in PostgreSQL, recorded in graph.json
    all             every step in order; what `docker compose up` runs

Settings come from the environment; see processor/settings.py and docker-compose.yml.
"""

import argparse
import logging
import sys

from processor import cards, database, graph, indexing, library
from processor.settings import Settings
from surveyscout_common.manifest import read_manifest

log = logging.getLogger("processor")


def run_build_library(settings: Settings, args: argparse.Namespace) -> None:
    """Build the library files from the latest (or a given) raw snapshot."""
    library.build_library(settings.data_dir, args.snapshot)


def run_cards(settings: Settings, args: argparse.Namespace) -> None:
    """Write cards for papers that have none, then re-render the library files."""
    provider = args.provider or settings.card_provider
    writer = cards.make_writer(provider, settings.openai_model, settings.deepseek_model)
    if writer is None:
        log.info("Card provider is 'none': skipping cards")
        return
    manifest = read_manifest(settings.library_dir)
    arxiv_version = manifest.inputs["arxiv"]
    records = library.read_jsonl_records(
        settings.data_dir / "raw" / "arxiv" / arxiv_version / "papers.jsonl"
    )
    existing = library.read_cards(settings.library_dir)
    limit = args.limit if args.limit is not None else settings.card_limit
    workers = 1 if provider == "heuristic" else settings.card_workers
    library.write_cards(
        settings.library_dir, cards.write_missing_cards(records, existing, writer, limit, workers)
    )
    library.build_library(settings.data_dir, arxiv_version)


def run_index_db(settings: Settings, args: argparse.Namespace) -> None:
    """Load the library into the database."""
    manifest = read_manifest(settings.library_dir)
    folder = settings.data_dir / "raw" / "arxiv" / manifest.inputs["arxiv"]
    records = library.read_jsonl_records(folder / "papers.jsonl")
    edges = []
    if "s2" in manifest.inputs:
        edges = library.read_edges(
            settings.data_dir / "raw" / "s2" / manifest.inputs["s2"] / "citations.jsonl"
        )
    engine = database.make_engine(settings.database_url)
    database.load_library(
        engine, records, edges, library.read_cards(settings.library_dir), manifest.version_id
    )


def run_chunk(settings: Settings, args: argparse.Namespace) -> None:
    """Chunk the library."""
    indexing.chunk_stage(settings)


def run_embed(settings: Settings, args: argparse.Namespace) -> None:
    """Embed the chunks."""
    indexing.embed_stage(settings)


def run_load(settings: Settings, args: argparse.Namespace) -> None:
    """Load the vectors into Chroma."""
    indexing.load_stage(settings, indexing.make_chroma_client(settings))


def run_graph(settings: Settings, args: argparse.Namespace) -> None:
    """Build the graph index from the chunks and load it into the database."""
    extractor = graph.make_extractor(
        args.extractor or settings.graph_extractor, settings.openai_model
    )
    if extractor is None:
        log.info("Concept extractor is 'none': skipping the graph index")
        return
    graph.graph_stage(settings, database.make_engine(settings.database_url), extractor)


def run_all(settings: Settings, args: argparse.Namespace) -> None:
    """Every step in order."""
    run_build_library(settings, args)
    run_cards(settings, args)
    run_index_db(settings, args)
    run_chunk(settings, args)
    run_embed(settings, args)
    run_load(settings, args)
    run_graph(settings, args)
    index = read_manifest(settings.library_dir)
    log.info("Pipeline done: library %s, %s", index.version_id, index.counts)


HANDLERS = {
    "build-library": run_build_library,
    "cards": run_cards,
    "index-db": run_index_db,
    "chunk": run_chunk,
    "embed": run_embed,
    "load": run_load,
    "graph": run_graph,
    "all": run_all,
}


def build_parser() -> argparse.ArgumentParser:
    """Define the commands and their options."""
    parser = argparse.ArgumentParser(prog="processor", description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command")
    for name in HANDLERS:
        command = commands.add_parser(name)
        command.add_argument("--snapshot", default="latest", help="raw paper snapshot version")
        command.add_argument(
            "--provider", default=None, help="card provider: heuristic|openai|deepseek|service|none"
        )
        command.add_argument("--limit", type=int, default=None, help="at most N new cards")
        command.add_argument(
            "--extractor", default=None, help="concept extractor: heuristic|openai|none"
        )
    commands.add_parser("help")
    return parser


def main(argv: list[str] | None = None, settings: Settings | None = None) -> int:
    """Parse the command line and run one command."""
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command not in HANDLERS:
        parser.print_help()
        return 0
    HANDLERS[args.command](settings or Settings.from_env(), args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
