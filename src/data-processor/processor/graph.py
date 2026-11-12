"""Graph indexing: concepts from every chunk, and papers linked by the concepts they share (L05).

Beside the vector index, the pipeline builds a graph index in PostgreSQL (library_schema.py):

    concepts           one row per concept: how many papers mention it, and its idf
    paper_concepts     which paper mentions which concept, in how many of its chunks
    paper_edges        paper-paper links: shared concepts weighted by idf, and citations
    communities        groups of densely linked papers (Louvain modularity), named by concepts

Two extractors exist, as for cards: `heuristic` (phrases between stopwords, no model; the same
code the mcp-service runs on queries) and `openai` (structured output, cleaner, one call per
chunk). Extraction is the costly part, so it is kept in
processed/concepts-<method>-<extractor>.jsonl and redone only when the chunks or the extractor
change. The graph is rebuilt from that file.

The mcp-service searches this graph together with Chroma (graph_search in mcp_server/library.py).
"""

import json
import logging
import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any, Protocol

from pydantic import BaseModel, Field
from sqlalchemy import Engine

from processor import database
from processor.indexing import _read_jsonl, _read_stage, _write_stage
from processor.library import read_edges
from processor.settings import Settings
from surveyscout_common.concepts import VERSION as CONCEPTS_VERSION
from surveyscout_common.concepts import extract_concepts, is_specific, normalize_concept
from surveyscout_common.manifest import (
    Manifest,
    make_version_id,
    read_manifest,
    sha256_file,
    stable_hash,
)

log = logging.getLogger(__name__)

GRAPH_FILE = "graph.json"
SHARED_SHOWN = 5  # shared concepts kept on an edge, to explain the link
LABEL_CONCEPTS = 5  # concepts that describe a community
MAX_PASSES = 50  # Louvain passes over the nodes per level; each pass that moves raises modularity


class ConceptExtractor(Protocol):
    """Anything that lists the concepts of a chunk."""

    name: str
    version: str  # changes when the extractor would answer differently, so the cache is redone

    def concepts(self, text: str) -> list[str]:
        """The chunk's concepts, normalized as in surveyscout_common.concepts."""
        ...


class HeuristicExtractor:
    """Phrases between stopwords and punctuation; no model, and the same code queries use."""

    name = "heuristic"
    version = CONCEPTS_VERSION

    def concepts(self, text: str) -> list[str]:
        """Every candidate phrase of the chunk."""
        return extract_concepts(text)


class ConceptDraft(BaseModel):
    """What the model is asked to fill for one chunk."""

    concepts: list[str] = Field(max_length=15, description="Key concepts, 1 to 4 words each")


CONCEPT_INSTRUCTIONS = (
    "List the key technical concepts of this text from a research paper: the methods, models, "
    "tasks, datasets and problems it is about. Write each as a short noun phrase of one to four "
    "words, named the way other papers would name it, e.g. 'retrieval-augmented generation' or "
    "'kv cache'. Use only what the text says."
)


class OpenAIExtractor:
    """Ask an OpenAI model for a chunk's concepts (Responses API with a Pydantic schema)."""

    def __init__(self, model: str, client: object | None = None) -> None:
        """Use an injected client in tests, or one built from OPENAI_API_KEY."""
        if client is None:
            from openai import OpenAI

            client = OpenAI()
        self._client = client
        self._model = model
        self.name = f"openai-{model}"
        self.version = stable_hash([CONCEPT_INSTRUCTIONS, CONCEPTS_VERSION])[:8]

    def concepts(self, text: str) -> list[str]:
        """The model's concepts, in the heuristic's form so that queries match them."""
        response = self._client.responses.parse(  # type: ignore[attr-defined]
            model=self._model,
            instructions=CONCEPT_INSTRUCTIONS,
            input=text,
            text_format=ConceptDraft,
        )
        draft: ConceptDraft = response.output_parsed
        names = (normalize_concept(phrase) for phrase in draft.concepts)
        return list(dict.fromkeys(name for name in names if name))


def make_extractor(provider: str, model: str) -> ConceptExtractor | None:
    """The extractor for a provider name: heuristic, openai, or none."""
    if provider == "none":
        return None
    if provider == "heuristic":
        return HeuristicExtractor()
    if provider == "openai":
        return OpenAIExtractor(model)
    raise ValueError(f"Unknown concept extractor {provider!r}; use heuristic, openai or none")


def extract_stage(
    settings: Settings, extractor: ConceptExtractor
) -> tuple[Manifest, list[dict[str, Any]]]:  # the stage manifest, and one row per chunk
    """The concepts of every chunk, extracted once per chunks version and extractor."""
    chunks_path = settings.processed_dir / f"chunks-{settings.chunk_method}.jsonl"
    chunks_manifest = _read_stage(chunks_path.with_suffix(".json"))
    if chunks_manifest is None:
        raise FileNotFoundError("No chunks yet: run `python -m processor.cli chunk` first")
    params = {
        "chunks": chunks_manifest.version_id,
        "extractor": extractor.name,
        "version": extractor.version,
    }
    out = settings.processed_dir / f"concepts-{settings.chunk_method}-{extractor.name}.jsonl"
    stage_path = out.with_suffix(".json")
    previous = _read_stage(stage_path)
    if previous and previous.params == params and out.exists():
        log.info("Concepts are up to date (%s)", previous.version_id)
        return previous, _read_jsonl(out)
    fallback = HeuristicExtractor()
    rows = []
    for done, chunk in enumerate(_read_jsonl(chunks_path), start=1):
        try:
            names = extractor.concepts(chunk["text"])
        except Exception:  # one failed chunk must not lose the others
            log.exception("Concepts failed for %s; using the heuristic", chunk["id"])
            names = fallback.concepts(chunk["text"])
        rows.append(
            {"id": chunk["id"], "arxiv_id": chunk["metadata"]["arxiv_id"], "concepts": names}
        )
        if done % 200 == 0:
            log.info("Concepts: %d chunks", done)
    out.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8", newline="\n")
    digest = sha256_file(out)
    manifest = Manifest(
        kind="concepts",
        version_id=make_version_id("concepts", {"params": params, "content": digest}),
        inputs={"chunks": chunks_manifest.version_id},
        params=params,
        counts={"chunks": len(rows), "mentions": sum(len(r["concepts"]) for r in rows)},
        files={out.name: digest},
    )
    log.info("Extracted concepts from %d chunks with %s", len(rows), extractor.name)
    return _write_stage(stage_path, manifest), rows


@dataclass
class Graph:
    """The graph index, as rows for the graph tables of library_schema."""

    concepts: list[dict[str, Any]] = field(default_factory=list)
    paper_concepts: list[dict[str, Any]] = field(default_factory=list)
    paper_edges: list[dict[str, Any]] = field(default_factory=list)
    communities: list[dict[str, Any]] = field(default_factory=list)
    paper_communities: list[dict[str, Any]] = field(default_factory=list)

    def rows(self) -> dict[str, list[dict[str, Any]]]:
        """The rows by table name, as database.load_graph takes them."""
        return {
            "concepts": self.concepts,
            "paper_concepts": self.paper_concepts,
            "paper_edges": self.paper_edges,
            "communities": self.communities,
            "paper_communities": self.paper_communities,
        }


def _concept_links(
    mentions: dict[str, Counter[str]],  # paper -> concept -> chunks that mention it
    idf: dict[str, float],  # the concepts kept, with their idf
    neighbors: int,  # links kept per paper, strongest first
) -> dict[tuple[str, str], tuple[float, list[str]]]:  # (a, b) with a < b -> weight, shared
    """Link papers that share specific concepts; the weight is the sum of their idf."""
    holders: dict[str, list[str]] = defaultdict(list)
    for paper in sorted(mentions):
        for concept in mentions[paper]:
            if concept in idf:
                holders[concept].append(paper)
    shared: dict[tuple[str, str], list[str]] = defaultdict(list)
    for concept, group in holders.items():
        for i, first in enumerate(group):
            for second in group[i + 1 :]:  # groups are sorted, so first < second
                shared[(first, second)].append(concept)
    weight = {
        pair: sum(idf[c] for c in names) for pair, names in shared.items() if is_specific(names)
    }
    ranked: dict[str, list[tuple[float, str]]] = defaultdict(list)
    for (first, second), value in weight.items():
        ranked[first].append((value, second))
        ranked[second].append((value, first))
    keep: set[tuple[str, str]] = set()
    for paper, links in ranked.items():
        for _, other in sorted(links, key=lambda link: (-link[0], link[1]))[:neighbors]:
            keep.add((min(paper, other), max(paper, other)))
    return {
        pair: (weight[pair], sorted(shared[pair], key=lambda c: (-idf[c], c))[:SHARED_SHOWN])
        for pair in sorted(keep)
    }


Links = dict[int, dict[int, float]]  # node -> neighbour -> weight, both directions, no loops


def _move_nodes(
    links: Links,
    loops: dict[int, float],  # node -> weight of the links inside it
    resolution: float,
) -> tuple[bool, dict[int, int]]:  # whether any node moved, and node -> community
    """One Louvain level: move each node to the neighbouring community that raises modularity
    most, in a fixed order, until no move raises it. Ties keep a node where it is."""
    total = sum(loops.values()) + sum(
        weight for node, near in links.items() for other, weight in near.items() if node < other
    )
    community = {node: node for node in links}
    if not total:
        return False, community
    degree = {node: sum(links[node].values()) + 2 * loops[node] for node in links}
    strength = dict(degree)  # the summed degree of each community's nodes
    moved = False
    for _ in range(MAX_PASSES):
        moves = 0
        for node in sorted(links):
            current = community[node]
            towards: dict[int, float] = defaultdict(float)
            for other, weight in links[node].items():
                towards[community[other]] += weight
            strength[current] -= degree[node]
            # the modularity gained by joining a community, up to a constant: links to it,
            # minus the links chance would give a node of this degree
            chance = resolution * degree[node] / (2 * total**2)
            best = current
            best_gain = towards.get(current, 0.0) / total - chance * strength[current]
            for target in sorted(towards):
                gain = towards[target] / total - chance * strength[target]
                if gain > best_gain:
                    best, best_gain = target, gain
            strength[best] += degree[node]
            if best != current:
                community[node] = best
                moves += 1
                moved = True
        if not moves:
            break
    return moved, community


def _aggregate(
    links: Links, loops: dict[int, float], community: dict[int, int]
) -> tuple[Links, dict[int, float]]:  # the graph of communities
    """Merge each community into one node: links between communities add up, links inside one
    become its loop."""
    merged: Links = {}
    merged_loops: dict[int, float] = defaultdict(float)
    for node, near in links.items():
        home = community[node]
        merged.setdefault(home, {})
        merged_loops[home] += loops[node]
        for other, weight in near.items():
            away = community[other]
            if away == home:
                merged_loops[home] += weight / 2  # an inside link is seen from both of its ends
            else:
                merged[home][away] = merged[home].get(away, 0.0) + weight
    return merged, dict(merged_loops)


def louvain(
    adjacency: dict[str, dict[str, float]],  # paper -> neighbour -> weight, both directions
    resolution: float = 1.0,  # above 1: more, smaller communities
) -> dict[str, int]:  # paper -> community label
    """Communities by modularity (Louvain): move papers between communities while modularity
    rises, merge each community into a single node, and repeat on that smaller graph.

    Modularity compares the links inside a community with what chance would give, so a dense
    graph still splits into topics; label propagation, tried first, put all 500 papers of the
    MS2 corpus into one community. Nodes are visited in a fixed order: every run agrees.
    """
    papers = sorted(adjacency)
    node_of = {paper: i for i, paper in enumerate(papers)}
    links: Links = {
        node_of[paper]: {node_of[other]: weight for other, weight in adjacency[paper].items()}
        for paper in papers
    }
    loops = dict.fromkeys(links, 0.0)
    membership = dict(node_of)  # paper -> its node in the current, merged graph
    while True:
        moved, community = _move_nodes(links, loops, resolution)
        if not moved:
            return membership
        membership = {paper: community[node] for paper, node in membership.items()}
        links, loops = _aggregate(links, loops, community)


def _describe(
    members: list[str], mentions: dict[str, Counter[str]], idf: dict[str, float]
) -> list[str]:  # the community's most typical concepts
    """Concepts that many members share and few other papers have: member count times idf."""
    count = Counter(c for paper in members for c in mentions[paper] if c in idf)
    shared = {c: n for c, n in count.items() if n >= 2} or count
    return sorted(shared, key=lambda c: (-shared[c] * idf[c], c))[:LABEL_CONCEPTS]


def build_graph(
    rows: list[dict[str, Any]],  # one per chunk: id, arxiv_id, concepts
    citations: list[tuple[str, str]],  # (citing, cited) arXiv ids; others are ignored
    max_df_ratio: float,  # a concept in more than this share of papers links too much to keep
    neighbors: int,  # concept links kept per paper, strongest first
) -> Graph:
    """Concepts, mentions, paper-paper links and communities from the chunks' concepts."""
    mentions: dict[str, Counter[str]] = defaultdict(Counter)
    for row in rows:
        mentions[row["arxiv_id"]].update(set(row["concepts"]))
    total = len(mentions)
    if not total:
        return Graph()
    df = Counter(concept for counts in mentions.values() for concept in counts)
    max_df = max(2, int(max_df_ratio * total))
    kept = sorted(concept for concept, n in df.items() if n <= max_df)
    ids = {name: i for i, name in enumerate(kept, start=1)}
    idf = {name: math.log(total / df[name]) for name in kept}
    graph = Graph(
        concepts=[
            {"concept_id": ids[n], "name": n, "document_frequency": df[n], "idf": round(idf[n], 4)}
            for n in kept
        ],
        paper_concepts=[
            {"arxiv_id": paper, "concept_id": ids[concept], "weight": weight}
            for paper in sorted(mentions)
            for concept, weight in sorted(mentions[paper].items())
            if concept in ids
        ],
    )
    adjacency: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    linkable = {name: value for name, value in idf.items() if df[name] >= 2}
    for (first, second), (weight, shared) in _concept_links(mentions, linkable, neighbors).items():
        for source, target in ((first, second), (second, first)):
            graph.paper_edges.append(
                {
                    "source_arxiv_id": source,
                    "target_arxiv_id": target,
                    "relation": "concepts",
                    "weight": round(weight, 4),
                    "shared": shared,
                }
            )
            adjacency[source][target] += weight
    cited_pairs = {
        (min(a, b), max(a, b)) for a, b in citations if a in mentions and b in mentions and a != b
    }
    citation_weight = math.log(total)  # as strong as a concept no other paper has
    for first, second in sorted(cited_pairs):
        for source, target in ((first, second), (second, first)):
            graph.paper_edges.append(
                {
                    "source_arxiv_id": source,
                    "target_arxiv_id": target,
                    "relation": "citation",
                    "weight": round(citation_weight, 4),
                    "shared": [],
                }
            )
            adjacency[source][target] += citation_weight
    groups: dict[int, list[str]] = defaultdict(list)
    for paper, label in louvain(adjacency).items():
        groups[label].append(paper)
    ordered = sorted((g for g in groups.values() if len(g) >= 2), key=lambda g: (-len(g), g[0]))
    for community_id, members in enumerate(ordered, start=1):
        typical = _describe(members, mentions, idf)
        graph.communities.append(
            {
                "community_id": community_id,
                "size": len(members),
                "label": ", ".join(typical[:3]) or "no shared concepts",
                "concepts": typical,
            }
        )
        graph.paper_communities += [
            {"arxiv_id": paper, "community_id": community_id} for paper in members
        ]
    return graph


def graph_stage(settings: Settings, engine: Engine, extractor: ConceptExtractor) -> Manifest:
    """Extract concepts, build the graph and load it into the database; skipped when unchanged."""
    concepts_manifest, rows = extract_stage(settings, extractor)
    library = read_manifest(settings.library_dir)
    s2_version = library.inputs.get("s2")
    params = {
        "concepts": concepts_manifest.version_id,
        "extractor": extractor.name,
        "citations": s2_version,
        "max_df_ratio": settings.graph_max_df_ratio,
        "neighbors": settings.graph_neighbors,
    }
    stage_path = settings.processed_dir / GRAPH_FILE
    previous = _read_stage(stage_path)
    if previous and previous.params == params and database.graph_counts(engine) == previous.counts:
        log.info("Graph is up to date (%s)", previous.version_id)
        return previous
    citations: list[tuple[str, str]] = []
    if s2_version:
        edges = read_edges(settings.data_dir / "raw" / "s2" / s2_version / "citations.jsonl")
        citations = [(e.citing_arxiv_id, e.cited_arxiv_id) for e in edges if e.cited_arxiv_id]
    graph = build_graph(rows, citations, settings.graph_max_df_ratio, settings.graph_neighbors)
    counts = database.load_graph(engine, graph.rows())
    manifest = Manifest(
        kind="graph",
        version_id=make_version_id("graph", {"params": params, "counts": counts}),
        inputs={"library": library.version_id, "concepts": concepts_manifest.version_id},
        params=params,
        counts=counts,
    )
    log.info("Graph %s: %s", manifest.version_id, counts)
    return _write_stage(stage_path, manifest)
