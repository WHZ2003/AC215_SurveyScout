from datetime import UTC, datetime

import pytest

from surveyscout_common.manifest import (
    Manifest,
    make_version_id,
    read_manifest,
    resolve_version,
    set_latest,
    sha256_file,
    stable_hash,
    write_manifest,
)


def test_stable_hash_ignores_key_order():
    assert stable_hash({"a": 1, "b": [1, 2]}) == stable_hash({"b": [1, 2], "a": 1})


def test_version_id_is_readable_and_content_addressed():
    when = datetime(2026, 10, 11, tzinfo=UTC)
    first = make_version_id("arxiv", {"cats": ["cs.CL"]}, when)
    assert first.startswith("arxiv-20261011-")
    assert first == make_version_id("arxiv", {"cats": ["cs.CL"]}, when)
    assert first != make_version_id("arxiv", {"cats": ["cs.LG"]}, when)


def test_manifest_round_trip(tmp_path):
    data = tmp_path / "papers.jsonl"
    data.write_text("{}\n")
    manifest = Manifest(
        kind="raw-arxiv",
        version_id="arxiv-20261011-deadbeef",
        params={"categories": ["cs.CL"]},
        counts={"papers": 1},
        files={"papers.jsonl": sha256_file(data)},
    )
    write_manifest(tmp_path, manifest)
    assert read_manifest(tmp_path) == manifest


def test_resolve_latest_and_explicit_versions(tmp_path):
    (tmp_path / "v1").mkdir()
    set_latest(tmp_path, "v1")
    assert resolve_version(tmp_path) == tmp_path / "v1"
    assert resolve_version(tmp_path, "v1") == tmp_path / "v1"
    with pytest.raises(FileNotFoundError):
        resolve_version(tmp_path, "v2")


def test_resolve_latest_without_pointer_explains_what_to_run(tmp_path):
    with pytest.raises(FileNotFoundError, match="run the step"):
        resolve_version(tmp_path)
