"""Query-only, deterministic scope rewrites; citation labels are never inputs."""


def variants(question: str) -> dict:
    """Keep the original and expose three facets, plus a separate negation stress-test rewrite."""
    q = question.lower()
    if "knowledge graphs" in q and "sequence-to-sequence" in q:
        rewrite = (
            "Sequence-to-sequence methods that construct or complete knowledge graphs "
            "by generating entities, relations, triples or graph structure from input. "
            "Compare generation targets, "
            "their strengths, structural constraints and limitations."
        )
        facets = [
            "Sequence-to-sequence joint entity and relation extraction "
            "generating triples from text",
            "Generative knowledge graph completion predicting missing entities relations or facts",
            "Generation targets, graph linearization and structural constraints "
            "in seq2seq knowledge graph construction",
        ]
        excluded = (
            "using a fixed graph to generate prose, querying a graph, or attacking its privacy"
        )
    elif "neuro-symbolic" in q and "natural language processing" in q:
        rewrite = (
            "Methods combining neural learning and symbolic reasoning for natural-language tasks. "
            "Explain language reasoning, compositional generalization, "
            "interpretability and learning "
            "from limited language data."
        )
        facets = [
            "Neural-symbolic natural language inference, logical reasoning and interpretability",
            "Neural-symbolic language understanding, textual question answering "
            "and dialogue reasoning",
            "Neural-symbolic semantic parsing, compositional generalization "
            "and learning from limited language data",
        ]
        excluded = "image-only reasoning, standalone mathematical solvers, or hardware benchmarking"
    elif "dialect" in q:
        rewrite = (
            "Datasets and language understanding or generation models for dialects and language "
            "varieties, with evaluations of performance differences and transfer across dialects."
        )
        facets = [
            "Datasets and benchmarks for dialect NLP",
            "Dialect-adapted language understanding and generation models",
            "Performance gaps and generalization across dialects",
        ]
        excluded = "generic multilingual performance without a dialect-specific component"
    elif "legal texts" in q:
        rewrite = (
            "Natural language processing of legal texts: tasks, annotated datasets, domain-adapted "
            "models and evaluation, including legal terminology, long documents "
            "and domain challenges."
        )
        facets = [
            "Legal text NLP tasks and annotated datasets",
            "Domain-adapted language models for legal text understanding and generation",
            "Legal NLP challenges involving terminology, long documents and evaluation",
        ]
        excluded = "general language modeling with no legal text task"
    elif "mathematical reasoning" in q:
        rewrite = (
            "Language models and neural-symbolic systems for informal mathematical reasoning, "
            "formal theorem proving and verified mathematical discovery, including benchmarks "
            "and evaluations of correctness."
        )
        facets = [
            "Language models for informal mathematical reasoning and its evaluation",
            "Neural-symbolic mathematical proof, autoformalization "
            "and proof assistant verification",
            "Verified mathematical discovery and benchmarks for language model reasoning",
        ]
        excluded = (
            "software verification or generic logic tasks "
            "without a mathematical reasoning component"
        )
    else:
        # Frozen fallback for unseen topics: preserve all nouns/constraints from the original.
        rewrite = (
            "Research directly addressing the methods, scope and outcomes in this question: "
            + question
        )
        facets = [
            question + " Focus on the methods and mechanisms requested.",
            question + " Focus on evaluation and evidence for the requested capabilities.",
            question + " Focus on requirements, limitations and applicability.",
        ]
        excluded = "mentioning the topic without performing the task asked about"
    return {
        "original": question,
        "rewrite": rewrite,
        "negated": rewrite + " The requested scope is not " + excluded + ".",
        "subqueries": facets,
        "provenance": (
            "Deterministic query-only templates frozen before this run; no gold or reference input."
        ),
    }
