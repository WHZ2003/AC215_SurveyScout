from processor import library
from surveyscout_common.manifest import read_manifest
from surveyscout_common.records import PaperCard


def test_build_library_writes_one_file_per_paper_with_citations(data_dir):
    manifest = library.build_library(data_dir)
    assert manifest.inputs == {"arxiv": "arxiv-test", "s2": "s2-test"}
    assert manifest.counts == {
        "papers": 3,
        "citations": 2,
        "citations_within_library": 1,
        "cards": 0,
    }
    files = sorted(p.name for p in (data_dir / "library" / "papers").iterdir())
    assert files == ["2401.00001.md", "2401.00002.md", "2401.00003.md"]
    citing = (data_dir / "library" / "papers" / "2401.00002.md").read_text()
    assert "- cites 2401.00001: Long-Context Retrieval Benchmarks" in citing
    cited = (data_dir / "library" / "papers" / "2401.00001.md").read_text()
    assert "- cited by 2401.00002: Graph Retrieval for Agents" in cited
    assert "- authors: Ada Lovelace, Alan Turing" in cited
    assert "_No card yet" in cited


def test_cards_survive_a_rebuild_and_change_the_version(data_dir):
    first = library.build_library(data_dir)
    card = PaperCard(
        arxiv_id="2401.00001",
        contribution="c",
        method="m",
        setting="s",
        key_result="k",
        limitation="l",
        generated_by="test",
    )
    library.write_cards(data_dir / "library", {card.arxiv_id: card})
    second = library.build_library(data_dir)
    assert second.counts["cards"] == 1
    assert second.version_id != first.version_id
    text = (data_dir / "library" / "papers" / "2401.00001.md").read_text()
    assert "- contribution: c" in text
    assert read_manifest(data_dir / "library") == second


def test_an_unchanged_library_keeps_its_version_on_a_later_run(data_dir):
    first = library.build_library(data_dir)
    again = library.build_library(data_dir)
    assert again.version_id == first.version_id
    assert again.created_at == first.created_at  # not re-dated: nothing changed


def test_a_missing_paper_file_is_rebuilt(data_dir):
    first = library.build_library(data_dir)
    (data_dir / "library" / "papers" / "2401.00001.md").unlink()
    again = library.build_library(data_dir)
    assert (data_dir / "library" / "papers" / "2401.00001.md").exists()
    assert again.files == first.files


def test_citations_for_another_snapshot_are_ignored(data_dir):
    manifest_path = data_dir / "raw" / "s2" / "s2-test" / "manifest.json"
    manifest_path.write_text(manifest_path.read_text().replace('"arxiv-test"', '"arxiv-other"'))
    manifest = library.build_library(data_dir)
    assert "s2" not in manifest.inputs
    assert manifest.counts["citations"] == 0


def test_missing_citation_snapshot_is_fine(data_dir):
    (data_dir / "raw" / "s2" / "LATEST").unlink()
    assert library.build_library(data_dir).counts["citations"] == 0
