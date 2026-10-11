import json
from datetime import date

from collector.kaggle_snapshot import read_snapshot


def write_rows(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))


ROWS = [
    {
        "id": "0704.0001",
        "title": "Old\n paper",
        "abstract": "About physics.",
        "categories": "hep-ph",
        "versions": [{"version": "v1", "created": "Mon, 2 Apr 2007 19:18:42 GMT"}],
        "authors_parsed": [["Balazs", "C.", ""]],
    },
    {
        "id": "2401.00002",
        "title": "New NLP paper",
        "abstract": "About language.",
        "categories": "cs.CL cs.LG",
        "versions": [{"version": "v1", "created": "Tue, 2 Jan 2024 10:00:00 GMT"}],
        "authors_parsed": [["Lovelace", "Ada", ""], ["Turing", "Alan", "Jr"]],
        "update_date": "2024-02-01",
        "journal-ref": "J. Example",
        "doi": "10.1/x",
        "comments": "8 pages",
    },
    {
        "id": "2402.00003",
        "title": "No versions",
        "abstract": "Missing dates.",
        "categories": "cs.CL",
        "authors": "Someone",
    },
]


def test_filters_by_category_and_date(tmp_path):
    path = tmp_path / "snapshot.json"
    write_rows(path, ROWS)
    records = list(read_snapshot(path, ["cs.CL"], date(2024, 1, 1), date(2024, 12, 31)))
    assert [r.arxiv_id for r in records] == ["2401.00002"]
    record = records[0]
    assert record.authors == ["Ada Lovelace", "Alan Turing Jr"]
    assert record.primary_category == "cs.CL"
    assert record.updated == date(2024, 2, 1)
    assert record.source == "kaggle-snapshot"


def test_no_filters_keeps_everything_and_falls_back_to_raw_authors(tmp_path):
    path = tmp_path / "snapshot.json"
    write_rows(path, ROWS)
    records = list(read_snapshot(path, []))
    assert len(records) == 3
    assert records[2].authors == ["Someone"]
    assert records[2].published is None


def test_max_results(tmp_path):
    path = tmp_path / "snapshot.json"
    write_rows(path, ROWS)
    assert len(list(read_snapshot(path, [], max_results=2))) == 2
