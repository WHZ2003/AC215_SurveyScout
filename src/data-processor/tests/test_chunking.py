import pytest

from processor.chunking import char_split, recursive_split, split

TEXT = ("Retrieval matters. " * 30).strip()


def test_char_split_windows_and_overlap():
    chunks = char_split("abcdefghij", size=4, overlap=1)
    assert chunks == ["abcd", "defg", "ghij"]


def test_char_split_count_matches_the_formula():
    # ceil((N - overlap) / (size - overlap)) chunks: (10000 - 20) / 330 -> 31
    assert len(char_split("x" * 10_000, size=350, overlap=20)) == 31


def test_short_text_is_one_chunk_and_blank_text_none():
    assert char_split("short", 100, 10) == ["short"]
    assert recursive_split("short", 100, 10) == ["short"]
    assert char_split("   ", 100, 10) == []
    assert recursive_split("  ", 100, 10) == []


@pytest.mark.parametrize("splitter", [char_split, recursive_split])
def test_overlap_must_be_smaller_than_size(splitter):
    with pytest.raises(ValueError, match="overlap"):
        splitter("text", 10, 10)


def test_recursive_split_respects_size_and_cuts_between_sentences():
    chunks = recursive_split(TEXT, size=100, overlap=20)
    assert len(chunks) > 1
    assert all(len(c) <= 100 for c in chunks)
    assert all(c.startswith("Retrieval") for c in chunks)


def test_recursive_split_overlaps_consecutive_chunks():
    chunks = recursive_split(TEXT, size=100, overlap=40)
    assert chunks[0][-15:] in chunks[1]


def test_recursive_split_falls_back_to_characters_for_one_long_word():
    chunks = recursive_split("x" * 250, size=100, overlap=10)
    assert all(len(c) <= 100 for c in chunks)
    assert "".join(chunks).count("x") >= 250


def test_recursive_split_prefers_paragraphs():
    text = "First paragraph here.\n\nSecond paragraph here."
    assert recursive_split(text, size=30, overlap=0) == [
        "First paragraph here.",
        "Second paragraph here.",
    ]


def test_split_by_name():
    assert split("abc", "char", 2, 0) == ["ab", "c"]
    with pytest.raises(ValueError, match="Unknown chunk method"):
        split("abc", "semantic", 2, 0)
