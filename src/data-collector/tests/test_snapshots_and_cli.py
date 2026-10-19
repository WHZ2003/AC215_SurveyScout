import json
from pathlib import Path

from collector import cli, snapshots
from collector.arxiv_api import ArxivClient
from surveyscout_common.manifest import read_manifest, resolve_version
from surveyscout_common.records import CitationEdge, PaperRecord

FEED = (Path(__file__).parent / "fixtures" / "arxiv_feed.xml").read_text()


def record(arxiv_id):
    return PaperRecord(arxiv_id=arxiv_id, title="t", abstract="a", source="arxiv-api")


def test_write_papers_deduplicates_sorts_and_points_latest(tmp_path):
    manifest = snapshots.write_papers(tmp_path, [record("2"), record("1"), record("2v2")], {"q": 1})
    folder = resolve_version(tmp_path)
    assert folder.name == manifest.version_id
    assert [r.arxiv_id for r in snapshots.read_papers(folder)] == ["1", "2"]
    assert read_manifest(folder).counts == {"papers": 2}
    assert not (tmp_path / "_incoming").exists()


def test_same_parameters_reuse_the_snapshot_unless_forced(tmp_path):
    first = snapshots.write_papers(tmp_path, [record("1")], {"q": 1})
    assert snapshots.reusable(tmp_path, {"q": 1}, force=False) == first
    assert snapshots.reusable(tmp_path, {"q": 1}, force=True) is None
    assert snapshots.reusable(tmp_path, {"q": 2}, force=False) is None


def test_write_citations_counts_edges_to_arxiv(tmp_path):
    edges = [
        CitationEdge(citing_arxiv_id="1", cited_arxiv_id="2"),
        CitationEdge(citing_arxiv_id="1", cited_s2_id="x"),
    ]
    manifest = snapshots.write_citations(tmp_path, edges, {"papers": "v"}, "arxiv-v")
    assert manifest.counts == {"edges": 2, "edges_to_arxiv": 1, "papers_failed": 0}
    assert manifest.inputs == {"arxiv": "arxiv-v"}


class FakeScholar:
    def references(self, ids):
        return [CitationEdge(citing_arxiv_id=i, cited_arxiv_id="1706.03762") for i in ids]


def fake_arxiv():
    import httpx

    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=FEED)))
    return ArxivClient(client=http, delay_seconds=0)


def test_cli_arxiv_then_references(tmp_path):
    parser = cli.build_parser()
    args = parser.parse_args(["--data-dir", str(tmp_path), "arxiv", "--max-results", "2"])
    papers = cli.run_arxiv(args, client=fake_arxiv())
    assert papers.counts == {"papers": 2}
    args = parser.parse_args(["--data-dir", str(tmp_path), "references"])
    citations = cli.run_references(args, client=FakeScholar())
    assert citations.inputs == {"arxiv": papers.version_id}
    assert citations.counts["edges"] == 2
    again = cli.run_arxiv(
        parser.parse_args(["--data-dir", str(tmp_path), "arxiv", "--max-results", "2"]),
        client=fake_arxiv(),
    )
    assert again.version_id == papers.version_id


def test_cli_kaggle(tmp_path):
    source = tmp_path / "snapshot.json"
    row = {
        "id": "2401.00002",
        "title": "t",
        "abstract": "a",
        "categories": "cs.CL",
        "versions": [{"version": "v1", "created": "Tue, 2 Jan 2024 10:00:00 GMT"}],
    }
    source.write_text(json.dumps(row) + "\n")
    argv = ["--data-dir", str(tmp_path), "kaggle", "--input", str(source)]
    assert cli.main(argv) == 0
    folder = resolve_version(tmp_path / "raw" / "arxiv")
    assert read_manifest(folder).params["source"] == "kaggle-snapshot"


def test_an_incomplete_citation_snapshot_fetches_only_the_missing_papers(tmp_path):
    parser = cli.build_parser()
    papers = cli.run_arxiv(
        parser.parse_args(["--data-dir", str(tmp_path), "arxiv", "--max-results", "2"]),
        client=fake_arxiv(),
    )
    ids = [r.arxiv_id for r in snapshots.read_papers(tmp_path / "raw/arxiv" / papers.version_id)]

    class RateLimited(FakeScholar):
        """Answers for the first paper; the second one's batch keeps failing."""

        def __init__(self):
            self.asked = []
            self.failed_ids = []

        def references(self, wanted):
            self.asked.extend(wanted)
            self.failed_ids = [i for i in wanted if i == ids[1]]
            return super().references([i for i in wanted if i != ids[1]])

    class Recovered(FakeScholar):
        def __init__(self):
            self.asked = []

        def references(self, wanted):
            self.asked.extend(wanted)
            return super().references(wanted)

    args = parser.parse_args(["--data-dir", str(tmp_path), "references"])
    first = cli.run_references(args, client=RateLimited())
    assert (first.counts["papers_failed"], first.counts["edges"]) == (1, 1)
    retry = Recovered()
    second = cli.run_references(args, client=retry)  # not reused: it was incomplete
    assert retry.asked == [ids[1]]  # only the missing paper is fetched again
    assert (second.counts["papers_failed"], second.counts["edges"]) == (0, 2)  # edges merged
    assert cli.run_references(args, client=Recovered()) == second  # complete: reused


def test_cli_all_survives_citation_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(cli.arxiv_api, "ArxivClient", lambda **_: fake_arxiv())

    class Broken:
        def __init__(self, **_):
            pass

        def references(self, ids):
            raise RuntimeError("API down")

    monkeypatch.setattr(cli, "SemanticScholarClient", Broken)
    assert cli.main(["--data-dir", str(tmp_path), "all", "--max-results", "2"]) == 0
    assert (tmp_path / "raw" / "arxiv" / "LATEST").exists()


def test_cli_help_and_no_command(capsys):
    assert cli.main(["help"]) == 0
    assert "arxiv" in capsys.readouterr().out
    assert cli.main([]) == 0
