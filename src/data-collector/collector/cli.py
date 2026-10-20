"""Command line of the data collector. Run `python -m collector.cli help` for the commands.

Every option has an environment variable, so docker-compose.yml can set the defaults:

    DATA_DIR              where raw/ is written                     /data in the container
    COLLECT_CATEGORIES    comma-separated arXiv categories          cs.CL,cs.LG
    COLLECT_DATE_FROM     first submission day, YYYY-MM-DD          2024-01-01
    COLLECT_DATE_TO       last submission day, YYYY-MM-DD           2024-12-31
    COLLECT_MAX_RESULTS   how many papers to collect                500
    COLLECT_REFERENCES    also collect citation edges (true/false)  true
    S2_API_KEY            optional Semantic Scholar key             (unset)
"""

import argparse
import logging
import os
import sys
from datetime import date
from pathlib import Path

from collector import arxiv_api, kaggle_snapshot, snapshots
from collector.semantic_scholar import SemanticScholarClient
from surveyscout_common.manifest import Manifest, resolve_version

log = logging.getLogger("collector")


def _env_list(name: str, default: str) -> list[str]:
    """Read a comma-separated environment variable as a list."""
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


def _env_date(name: str, default: str) -> date | None:
    """Read a YYYY-MM-DD environment variable; an empty value means no limit."""
    value = os.environ.get(name, default).strip()
    return date.fromisoformat(value) if value else None


def _paper_params(args: argparse.Namespace, source: str) -> dict:
    """The parameters that define a paper snapshot; the same parameters reuse the snapshot."""
    return {
        "source": source,
        "categories": sorted(args.categories),
        "date_from": args.date_from.isoformat() if args.date_from else None,
        "date_to": args.date_to.isoformat() if args.date_to else None,
        "max_results": args.max_results,
    }


def run_arxiv(args: argparse.Namespace, client: arxiv_api.ArxivClient | None = None) -> Manifest:
    """Collect papers from the arXiv API into a new snapshot, or reuse an identical one."""
    parent = args.data_dir / "raw" / "arxiv"
    params = _paper_params(args, "arxiv-api")
    if reused := snapshots.reusable(parent, params, args.force):
        return reused
    client = client or arxiv_api.ArxivClient(delay_seconds=args.delay)
    query = arxiv_api.build_query(args.categories, args.date_from, args.date_to)
    log.info("arXiv query: %s (up to %d papers)", query, args.max_results)
    records = client.search(query, args.max_results, page_size=args.page_size)
    return snapshots.write_papers(parent, records, params)


def run_kaggle(args: argparse.Namespace) -> Manifest:
    """Filter the Kaggle arXiv snapshot into a new paper snapshot."""
    parent = args.data_dir / "raw" / "arxiv"
    params = _paper_params(args, "kaggle-snapshot") | {"input": args.input.name}
    if reused := snapshots.reusable(parent, params, args.force):
        return reused
    records = kaggle_snapshot.read_snapshot(
        args.input, args.categories, args.date_from, args.date_to, args.max_results
    )
    return snapshots.write_papers(parent, records, params)


def run_references(
    args: argparse.Namespace, client: SemanticScholarClient | None = None
) -> Manifest:
    """Collect the citation edges of every paper in a paper snapshot."""
    papers_folder = resolve_version(args.data_dir / "raw" / "arxiv", args.snapshot)
    parent = args.data_dir / "raw" / "s2"
    params = {"papers": papers_folder.name, "limit": args.limit}
    reused = snapshots.reusable(parent, params, args.force)
    if reused and not reused.counts.get("papers_failed"):
        return reused
    ids = [record.arxiv_id for record in snapshots.read_papers(papers_folder)][: args.limit]
    kept: list = []
    if reused:  # incomplete: keep what arrived, fetch only the papers still missing
        kept, missing = snapshots.read_citations(parent / reused.version_id)
        if missing is None:  # an older snapshot without the list: fetch everything again
            kept, missing = [], ids
        log.info(
            "%s misses %d papers' references: fetching only those", reused.version_id, len(missing)
        )
        ids = [arxiv_id for arxiv_id in ids if arxiv_id in set(missing)]
    client = client or SemanticScholarClient(api_key=os.environ.get("S2_API_KEY") or None)
    edges = kept + list(client.references(ids))
    failed = list(getattr(client, "failed_ids", []))
    if failed:
        log.warning(
            "%d papers have no references yet (rate limit); the next run fetches only them",
            len(failed),
        )
    return snapshots.write_citations(parent, edges, params, papers_folder.name, failed)


def run_all(args: argparse.Namespace) -> None:
    """Collect papers from the arXiv API, then their citation edges unless turned off."""
    papers = run_arxiv(args)
    if os.environ.get("COLLECT_REFERENCES", "true").lower() == "true":
        args.snapshot = papers.version_id
        try:
            run_references(args)
        except Exception:  # citations enrich the graph but are not required to continue
            log.exception("Citation collection failed; the paper snapshot is still usable")


def build_parser() -> argparse.ArgumentParser:
    """Define the commands and their options."""
    parser = argparse.ArgumentParser(prog="collector", description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--data-dir", type=Path, default=Path(os.environ.get("DATA_DIR", "../../data"))
    )
    commands = parser.add_subparsers(dest="command")

    def paper_options(command: argparse.ArgumentParser) -> None:
        """Options shared by the two paper sources."""
        command.add_argument(
            "--categories", nargs="+", default=_env_list("COLLECT_CATEGORIES", "cs.CL,cs.LG")
        )
        command.add_argument(
            "--date-from",
            type=date.fromisoformat,
            default=_env_date("COLLECT_DATE_FROM", "2024-01-01"),
        )
        command.add_argument(
            "--date-to", type=date.fromisoformat, default=_env_date("COLLECT_DATE_TO", "2024-12-31")
        )
        command.add_argument(
            "--max-results", type=int, default=int(os.environ.get("COLLECT_MAX_RESULTS", "500"))
        )
        command.add_argument(
            "--force", action="store_true", help="collect even if a snapshot matches"
        )

    arxiv = commands.add_parser("arxiv", help="collect papers from the arXiv API")
    paper_options(arxiv)
    arxiv.add_argument("--page-size", type=int, default=200)
    arxiv.add_argument("--delay", type=float, default=3.0, help="seconds between API requests")

    kaggle = commands.add_parser("kaggle", help="filter the Kaggle arXiv metadata snapshot")
    paper_options(kaggle)
    kaggle.add_argument(
        "--input", type=Path, required=True, help="arxiv-metadata-oai-snapshot.json"
    )

    references = commands.add_parser("references", help="collect citation edges for a snapshot")
    references.add_argument("--snapshot", default="latest", help="paper snapshot version id")
    references.add_argument("--limit", type=int, default=None, help="only the first N papers")
    references.add_argument("--force", action="store_true")

    everything = commands.add_parser("all", help="arxiv, then references (the compose default)")
    paper_options(everything)
    everything.add_argument("--page-size", type=int, default=200)
    everything.add_argument("--delay", type=float, default=3.0)
    everything.add_argument("--limit", type=int, default=None)

    commands.add_parser("help", help="show this help")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Parse the command line and run one command."""
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    parser = build_parser()
    args = parser.parse_args(argv)
    handlers = {
        "arxiv": run_arxiv,
        "kaggle": run_kaggle,
        "references": run_references,
        "all": run_all,
    }
    if args.command not in handlers:
        parser.print_help()
        return 0
    handlers[args.command](args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
