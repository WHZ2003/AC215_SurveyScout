from surveyscout_common.concepts import (
    extract_concepts,
    is_specific,
    normalize_concept,
    query_concepts,
)


def test_phrases_are_cut_at_stopwords_and_punctuation():
    concepts = extract_concepts("We propose Retrieval-Augmented Generation for LLMs. It works.")
    assert "retrieval augmented generation" in concepts
    assert "llm" in concepts
    assert not {"we", "propose", "for", "it", "work"} & set(concepts)
    assert "generation llm" not in concepts  # 'for' sits between them


def test_hyphens_and_plurals_meet_their_plain_forms():
    assert "long context" in extract_concepts("long-context benchmarks")
    assert "neural language model" in extract_concepts("Neural Language Models")
    assert "kv cache" in extract_concepts("KV caches")
    assert "retrieval strategy" in extract_concepts("retrieval strategies")
    assert "time series" in extract_concepts("time series")


def test_single_words_are_concepts_only_when_written_as_names():
    concepts = extract_concepts("We fine-tune LoRA adapters on BERT. Designed samples help.")
    assert {"lora", "bert"} <= set(concepts)
    assert not {"adapter", "designed", "sample"} & set(concepts)
    assert "adapter" in query_concepts("LoRA adapters")  # queries keep every content word


def test_filler_and_broad_words_never_make_a_concept():
    concepts = extract_concepts("a novel retrieval framework")
    assert "retrieval framework" in concepts
    assert "novel retrieval" not in concepts
    assert "framework" not in query_concepts("a novel retrieval framework")
    assert not {"learning model", "model training"} & set(
        extract_concepts("the learning model and its model training")
    )
    assert "art performance" not in extract_concepts("state-of-the-art performance on GLUE")
    assert "glue" in extract_concepts("state-of-the-art performance on GLUE")


def test_adverbs_and_numbers_end_a_phrase():
    concepts = extract_concepts("selectively access 30 long documents")
    assert "selectively access" not in concepts
    assert "access 30" not in concepts
    assert "long document" in concepts


def test_extraction_is_deterministic_and_unique():
    text = "kv cache compression and kv cache eviction"
    assert extract_concepts(text) == extract_concepts(text)
    assert len(extract_concepts(text)) == len(set(extract_concepts(text)))
    assert extract_concepts("") == []


def test_long_phrases_are_capped_at_four_words():
    concepts = extract_concepts("sparse mixture expert routing layer")
    assert all(len(c.split()) <= 4 for c in concepts)
    assert "sparse mixture expert routing" in concepts


def test_normalize_concept_puts_model_output_in_the_same_form():
    assert normalize_concept("  Neural Language Models ") == "neural language model"
    assert normalize_concept("Retrieval-Augmented Generation") == "retrieval augmented generation"
    assert normalize_concept("Hallucination") == "hallucination"  # a model may name one word
    assert normalize_concept("a novel framework") is None
    assert normalize_concept("learning model") is None
    assert normalize_concept("the") is None
    assert normalize_concept("one two three four five six") is None
    assert normalize_concept("") is None


def test_one_shared_word_is_not_enough_evidence():
    assert not is_specific(["window"])
    assert not is_specific([])
    assert is_specific(["kv cache"])
    assert is_specific(["kv", "cache"])
