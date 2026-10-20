from sqlalchemy import create_engine, func, select

from processor import cli, indexing
from surveyscout_common.library_schema import citations, paper_authors, papers
from surveyscout_common.manifest import read_manifest


def test_all_runs_every_stage_and_is_idempotent(settings):
    assert cli.main(["all"], settings=settings) == 0
    engine = create_engine(settings.database_url)
    with engine.connect() as connection:
        assert connection.execute(select(func.count()).select_from(papers)).scalar_one() == 3
        assert connection.execute(select(func.count()).select_from(paper_authors)).scalar_one() == 5
        assert connection.execute(select(func.count()).select_from(citations)).scalar_one() == 2
    index = read_manifest(settings.processed_dir.parent / "library")
    assert index.counts["cards"] == 3
    stage = indexing._read_stage(settings.processed_dir / indexing.INDEX_FILE)
    assert stage.params["collection"] == "papers-recursive-hashing-256"
    assert stage.params["embedder"] == "hashing-256"
    assert stage.counts["papers"] == 3
    chunks = stage.counts["chunks"]
    assert chunks >= 3
    # a second run reuses chunks, embeddings and the collection
    before = (settings.processed_dir / "embeddings-recursive-hashing-256.json").read_text()
    assert cli.main(["all"], settings=settings) == 0
    assert (settings.processed_dir / "embeddings-recursive-hashing-256.json").read_text() == before
    client = indexing.make_chroma_client(settings)
    collection = client.get_collection("papers-recursive-hashing-256")
    assert collection.count() == chunks
    assert collection.metadata["embedder"] == "hashing-256"


def test_semantic_chunks_record_the_model_that_cut_them(settings):
    from dataclasses import replace

    semantic = replace(settings, chunk_method="semantic")
    assert cli.main(["all"], settings=semantic) == 0
    chunks = indexing._read_stage(semantic.processed_dir / "chunks-semantic.json")
    assert chunks.params["embedder"] == "hashing-256"
    stage = indexing._read_stage(semantic.processed_dir / indexing.INDEX_FILE)
    assert stage.params["collection"] == "papers-semantic-hashing-256"
    assert stage.counts["chunks"] >= 3


def test_cards_none_and_help(settings, capsys):
    assert cli.main(["build-library"], settings=settings) == 0
    assert cli.main(["cards", "--provider", "none"], settings=settings) == 0
    assert read_manifest(settings.data_dir / "library").counts["cards"] == 0
    assert cli.main(["help"], settings=settings) == 0
    assert "build-library" in capsys.readouterr().out


def test_embed_and_load_need_their_inputs(settings):
    import pytest

    with pytest.raises(FileNotFoundError, match="chunk"):
        indexing.embed_stage(settings)
    with pytest.raises(FileNotFoundError, match="embed"):
        indexing.load_stage(settings, client=None, embedder_name="hashing-256")
