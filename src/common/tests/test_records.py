from datetime import date

import pytest
from pydantic import ValidationError

from surveyscout_common.records import (
    CitationEdge,
    PaperRecord,
    clean_text,
    normalize_arxiv_id,
    paper_file_name,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2401.01234", "2401.01234"),
        ("2401.01234v3", "2401.01234"),
        ("arXiv:2401.01234v1", "2401.01234"),
        ("http://arxiv.org/abs/2401.01234v2", "2401.01234"),
        ("https://arxiv.org/pdf/2401.01234v2.pdf", "2401.01234"),
        ("hep-th/9901001v1", "hep-th/9901001"),
    ],
)
def test_normalize_arxiv_id(raw, expected):
    assert normalize_arxiv_id(raw) == expected


def test_old_style_ids_get_a_file_name_without_slash():
    assert paper_file_name("hep-th/9901001v2") == "hep-th_9901001.md"


def test_clean_text_collapses_newlines_in_titles():
    assert clean_text("  Attention\n  Is All\tYou Need ") == "Attention Is All You Need"


def make_record(**overrides):
    fields = {
        "arxiv_id": "arXiv:2401.01234v2",
        "title": "A  Title\nOn Two Lines",
        "abstract": "Some\nabstract.",
        "published": date(2024, 1, 3),
        "source": "arxiv-api",
    }
    fields.update(overrides)
    return PaperRecord(**fields)


def test_paper_record_normalizes_id_and_text():
    record = make_record()
    assert record.arxiv_id == "2401.01234"
    assert record.title == "A Title On Two Lines"
    assert record.year == 2024
    assert record.text_for_embedding() == "A Title On Two Lines\n\nSome abstract."


def test_paper_record_without_date_has_no_year():
    assert make_record(published=None).year is None


def test_paper_record_requires_a_source():
    with pytest.raises(ValidationError):
        PaperRecord(arxiv_id="1", title="t", abstract="a")


def test_citation_edge_normalizes_both_ends():
    edge = CitationEdge(citing_arxiv_id="2401.00001v1", cited_arxiv_id="arXiv:1706.03762v5")
    assert (edge.citing_arxiv_id, edge.cited_arxiv_id) == ("2401.00001", "1706.03762")
    assert CitationEdge(citing_arxiv_id="2401.00001", cited_s2_id="abc").cited_arxiv_id is None
