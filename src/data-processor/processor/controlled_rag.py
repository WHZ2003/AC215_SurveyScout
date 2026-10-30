"""Bounded local retrieval/reranking ablations, with frozen gold and human review exports."""

import argparse
import json
import math
import random
import time
from pathlib import Path

import numpy as np

from processor.gold_repair import _verify
from processor.query_variants import variants
from processor.rerank import OnnxReranker, load_inputs, offline_only, rank_candidates
from surveyscout_common.evaluation import metrics
from surveyscout_common.experiment import DenseCache, StrictMiniLMEmbedder, read_rows, write_rows
from surveyscout_common.manifest import sha256_file, stable_hash
from surveyscout_common.retrieval import Filter, normalized

LOCAL_ARMS = [
    "B_ce_minilm",
    "D_mini_rewrite",
    "F_mini_multi",
    "H_rewrite_candidates",
    "I_subquery_candidates",
    "J_subquery_candidates_multi",
]
KS = (10, 20, 50, 100)


def save(path: Path, value: dict) -> None:
    """Write UTF-8 JSON artifacts."""
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def token_audit(scorer: OnnxReranker, query: str, document: str) -> dict:
    """Prove complete query repetition and document-token coverage across overflow windows."""
    full = scorer.tokenizer.encode(query, document)
    query_size = sum(s == 0 for s in full.sequence_ids)
    if not query.strip() or query_size + 3 + 64 >= 512:
        raise ValueError("Query is empty or too long")
    first = scorer.window_tokenizer.encode(query, document)
    windows = [first, *first.overflowing]
    query_ids = [t for t, s in zip(full.ids, full.sequence_ids, strict=True) if s == 0]
    doc_tokens = [
        (o, t) for o, t, s in zip(full.offsets, full.ids, full.sequence_ids, strict=True) if s == 1
    ]
    covered = set()
    for window in windows:
        if len(window.ids) > 512 or query_ids != [
            t for t, s in zip(window.ids, window.sequence_ids, strict=True) if s == 0
        ]:
            raise ValueError("Query truncation or excessive window length")
        covered.update(
            (o, t)
            for o, t, s in zip(window.offsets, window.ids, window.sequence_ids, strict=True)
            if s == 1
        )
    missing = sum(t not in covered for t in doc_tokens)
    if missing:
        raise ValueError("Document tokens lost")
    return {
        "query_tokens": len(query_ids),
        "document_tokens": len(doc_tokens),
        "pair_tokens": len(full.ids),
        "windows": len(windows),
        "max_window_tokens": max(len(w.ids) for w in windows),
        "uncovered_document_tokens": missing,
        "query_preserved": True,
    }


class ScoreCache:
    """Content-addressed local CE scores with model/window identities and full token audit."""

    def __init__(self, model: Path, folder: Path, config: dict) -> None:
        """Only local model files are accepted by the underlying verified loader."""
        self.scorer = OnnxReranker(model, config["batch_size"], config["threads"])
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)
        self.identity = stable_hash(
            {
                "model": self.scorer.identity,
                "implementation": sha256_file(Path(__file__).with_name("rerank.py")),
            }
        )
        self.fresh_pairs = 0
        self.timing_pairs = 0
        self.limit = config["max_inference_pairs"]

    def score(self, query: str, ids: list[str], papers: dict) -> tuple[dict, dict, dict]:
        """Score every candidate; never mix CE scores with retrieval-rank priors."""
        started = time.perf_counter()
        values, metadata, missing, keys = {}, {}, [], {}
        for pid in ids:
            text = papers[pid]["title"] + "\n\n" + papers[pid]["abstract"]
            metadata[pid] = token_audit(self.scorer, query, text)
            key = stable_hash({"model": self.identity, "query": query, "document": text})
            keys[pid] = key
            path = self.folder / (key + ".json")
            if path.exists():
                record = json.loads(path.read_text(encoding="utf-8"))
                if record["sha256"] != stable_hash(record["payload"]):
                    raise ValueError("Corrupt CE cache")
                payload = record["payload"]
                if payload["key"] != key or payload["metadata"] != metadata[pid]:
                    raise ValueError("CE cache contract mismatch")
                values[pid] = payload["score"]
            else:
                missing.append(pid)
        if self.fresh_pairs + self.timing_pairs + len(missing) > self.limit:
            raise ValueError("Local inference bound exceeded")
        inference_start = time.perf_counter()
        forward_seconds = 0.0
        if missing:
            scores, _ = self.scorer.score(
                query, [papers[p]["title"] + "\n\n" + papers[p]["abstract"] for p in missing]
            )
            forward_seconds = time.perf_counter() - inference_start
            for pid, score in zip(missing, scores, strict=True):
                payload = {"key": keys[pid], "score": score, "metadata": metadata[pid]}
                save(
                    self.folder / (keys[pid] + ".json"),
                    {"payload": payload, "sha256": stable_hash(payload)},
                )
                values[pid] = score
            self.fresh_pairs += len(missing)
        if not all(math.isfinite(v) for v in values.values()):
            raise ValueError("Nonfinite CE score")
        return (
            values,
            metadata,
            {
                "seconds": time.perf_counter() - started,
                "fresh_inference_and_cache_write_seconds": time.perf_counter() - inference_start,
                "fresh_pairs": len(missing),
                "model_forward_seconds": forward_seconds,
                "cache_hits": len(ids) - len(missing),
            },
        )


class LocalSearch:
    """Same MiniLM chunk cosine/max-paper retrieval, using local query encoding only."""

    def __init__(
        self,
        papers: dict,
        chunks: list[dict],
        matrix: np.ndarray,
        model: Path,
        cache: Path,
        excluded: frozenset[str],
    ) -> None:
        """Require existing local weights; network denial also prevents downloads."""
        from chromadb.utils.embedding_functions import ONNXMiniLM_L6_V2

        if not all((model / "onnx" / name).is_file() for name in ["model.onnx", "tokenizer.json"]):
            raise ValueError("Missing local MiniLM files")
        ONNXMiniLM_L6_V2.DOWNLOAD_PATH = model.resolve()
        self.cache = DenseCache(cache, StrictMiniLMEmbedder())
        self.papers, self.chunks, self.matrix = papers, chunks, normalized(matrix)
        self.excluded = excluded

    def retrieve(self, query: str, cutoff: str, depth: int = 100) -> tuple[list[str], dict]:
        """Filter before scoring; never use citation labels in retrieval."""
        start = time.perf_counter()
        vector = normalized([self.cache.embed_query(query)])[0]
        encoded = time.perf_counter()
        allowed = {
            pid for pid, p in self.papers.items() if Filter(cutoff, self.excluded).accepts(p)
        }
        positions = [i for i, c in enumerate(self.chunks) if c["arxiv_id"] in allowed]
        best = {}
        for start_at in range(0, len(positions), 4096):
            batch = positions[start_at : start_at + 4096]
            for pos, value in zip(batch, (self.matrix[batch] @ vector).tolist(), strict=True):
                pid = self.chunks[pos]["arxiv_id"]
                best[pid] = max(best.get(pid, -math.inf), value)
        ids = sorted(best, key=lambda pid: (-best[pid], pid))[:depth]
        if len(ids) < depth:
            raise ValueError("Too few eligible candidates")
        return ids, {
            "query_encoding_or_cache_seconds": encoded - start,
            "search_seconds": time.perf_counter() - encoded,
            "total_seconds": time.perf_counter() - start,
        }


def percentiles(scores: dict[str, float], universe: list[str]) -> dict[str, float]:
    """Average tied ranks, independent of candidate-set restriction."""
    ordered = sorted(universe, key=lambda p: (scores[p], p))
    result = {}
    i = 0
    while i < len(ordered):
        j = i + 1
        while j < len(ordered) and scores[ordered[j]] == scores[ordered[i]]:
            j += 1
        value = (i + j - 1) / 2 / max(1, len(ordered) - 1)
        result.update({p: value for p in ordered[i:j]})
        i = j
    return result


def multi_scores(tables: dict[str, dict], universe: list[str], weight: float) -> dict[str, float]:
    """Retain the original query as an explicit half-weight anchor after CE scoring."""
    original = percentiles(tables["original"], universe)
    subs = [percentiles(tables[f"sub{i}"], universe) for i in range(3)]
    return {p: weight * original[p] + (1 - weight) * max(s[p] for s in subs) for p in universe}


def diagnose(scorer: ScoreCache, packs: dict) -> list[dict]:
    """Synthetic direction/negation minimal pairs; not retrieval labels or tuning inputs."""
    rows = []
    for sid, pack in packs.items():
        question = pack["original"].lower()
        pairs = []
        if "knowledge graphs" in question and "sequence-to-sequence" in question:
            pairs.append(
                (
                    "text_to_graph_direction",
                    "Sequence-to-sequence graph processing",
                    "The model reads documents and generates entity-relation triples to construct "
                    "a knowledge graph. We compare generation targets "
                    "and structural constraints.",
                    "The model reads entity-relation triples from a supplied "
                    "knowledge graph and "
                    "generates documents. We compare generation targets "
                    "and structural constraints.",
                )
            )
        if "natural language processing" in question and "neuro-symbolic" in question:
            pairs.append(
                (
                    "neural_component_negation",
                    "Symbolic reasoning for language",
                    "The method combines a neural language encoder with symbolic rules "
                    "for language "
                    "inference and interpretable reasoning from limited data.",
                    "The method does not combine a neural language encoder with symbolic rules. "
                    "It uses only symbolic rules for language inference "
                    "and interpretable reasoning "
                    "from limited data.",
                )
            )
            pairs.append(
                (
                    "language_task_scope",
                    "A neural-symbolic reasoning framework",
                    "The model uses neural and symbolic methods "
                    "to answer natural language questions. "
                    "It learns a language model and reasoning rules from limited text data.",
                    "The model uses neural and symbolic methods to solve differential equations. "
                    "It does not learn a language model or answer natural language questions.",
                )
            )
        for name, title, positive, negative in pairs:
            papers = {
                "positive": {"title": title, "abstract": positive},
                "negative": {"title": title, "abstract": negative},
            }
            for query_name in ("original", "rewrite", "negated"):
                scores, _, _ = scorer.score(pack[query_name], list(papers), papers)
                rows.append(
                    {
                        "survey_id": sid,
                        "probe": name,
                        "query_name": query_name,
                        "query": pack[query_name],
                        "documents": papers,
                        "scores": scores,
                        "positive_minus_negative": scores["positive"] - scores["negative"],
                        "synthetic_not_retrieval_gold": True,
                    }
                )
    return rows


def export_blind(output: Path, tasks: list[dict], papers: dict, rankings: list[dict]) -> None:
    """Export shuffled query-paper pairs without method, score, rank or gold to reviewers."""
    selected = sorted({(r["survey_id"], p) for r in rankings for p in r["paper_ids"][:20]})
    random.Random(215).shuffle(selected)  # noqa: S311 - reproducible blind ordering
    queries = {t["survey_id"]: t["question"] for t in tasks}
    packet = []
    key = []
    template = []
    for i, (sid, pid) in enumerate(selected, 1):
        item = f"R{i:04d}"
        packet.append(
            {
                "item": item,
                "question": queries[sid],
                "title": papers[pid]["title"],
                "abstract": papers[pid]["abstract"],
            }
        )
        key.append(
            {
                "item": item,
                "survey_id": sid,
                "arxiv_id": pid,
                "ranks": {
                    r["profile"]: r["paper_ids"].index(pid) + 1
                    for r in rankings
                    if r["survey_id"] == sid and pid in r["paper_ids"]
                },
            }
        )
        template.append(
            {"item": item, "grade": None, "confidence": None, "evidence": None, "reason": None}
        )
    write_rows(output / "blind-papers.jsonl", packet)
    write_rows(output / "blind-key-private.jsonl", key)
    write_rows(output / "judgment-template.jsonl", template)
    save(
        output / "review-instructions.json",
        {
            "grades": {
                "2": "Directly addresses a core facet",
                "1": "Background/adjacent",
                "0": "Off target",
            },
            "uncertain": "Leave grade null and explain missing evidence",
            "reviewer_only": [
                "blind-papers.jsonl",
                "judgment-template.jsonl",
                "query-review.jsonl",
            ],
            "not_independent_until_reviewed": True,
        },
    )
    write_rows(
        output / "query-review.jsonl",
        [
            {
                "question": t["question"],
                **variants(t["question"]),
                "human_review": {
                    "negation_preserved": None,
                    "direction_preserved": None,
                    "facet_coverage": None,
                    "query_drift": None,
                },
            }
            for t in tasks
        ],
    )


def evaluate_rows(rows: list[dict], gold: dict[str, set[str]]) -> dict:
    """Average queries rather than paper pairs."""
    profiles = sorted({r["profile"] for r in rows})
    return {
        p: {
            m: sum(r["metrics"][m] for r in rows if r["profile"] == p)
            / sum(r["profile"] == p for r in rows)
            for m in next(r["metrics"] for r in rows if r["profile"] == p)
        }
        for p in profiles
    }


def experiment(
    tasks: list[dict],
    papers: dict,
    search: LocalSearch,
    qwen: dict,
    gold_views: dict,
    config: dict,
    model: Path,
    ce_cache: Path,
    output: Path,
    baseline: dict | None = None,
    selection: dict | None = None,
    context: dict | None = None,
) -> dict:
    """Run original controls before query and candidate ablations."""
    if len(tasks) > config["max_queries"]:
        raise ValueError("Query bound exceeded")
    stage = output.with_name(output.name + ".building")
    if output.exists() or stage.exists():
        raise FileExistsError("Fresh experiment output required")
    stage.mkdir(parents=True)
    scorer = ScoreCache(model, ce_cache, config)
    packs = {t["survey_id"]: variants(t["question"]) for t in tasks}
    save(
        stage / "protocol.json",
        {
            "config": config,
            "query_packs": packs,
            "model": scorer.scorer.identity,
            "implementation": {
                p.name: sha256_file(p)
                for p in [
                    Path(__file__),
                    Path(__file__).with_name("query_variants.py"),
                    Path(__file__).with_name("rerank.py"),
                ]
            },
            "gold_used_for_queries_or_scoring": False,
            "network_disabled": True,
            "paid_api_calls": 0,
            "query_multi_formula": (
                "0.5 original CE rank percentile + 0.5 max(subquery CE percentiles)"
            ),
            "selection": selection,
            "context": context,
            "qwen_available": bool(qwen),
        },
    )
    for name in ("controlled_rag.py", "query_variants.py", "rerank.py"):
        (stage / (name + ".snapshot")).write_bytes(Path(__file__).with_name(name).read_bytes())
    core = []
    all_rows = []
    scores_log = []
    timings = []
    candidate_log = []
    rankings = []
    data = {}

    def add(
        sid: str,
        name: str,
        ids: list[str],
        candidate_ids: list[str],
        mini: list[str],
        elapsed: float,
    ) -> None:
        rankings.append({"survey_id": sid, "profile": name, "paper_ids": ids})
        for view, gs in gold_views.items():
            hits = set(ids[:20]) & gs[sid]
            extras = set(candidate_ids) - set(mini)
            all_rows.append(
                {
                    "survey_id": sid,
                    "profile": name,
                    "gold_view": view,
                    "metrics": metrics(ids, gs[sid], KS),
                    "hits20": len(hits),
                    "candidate_count": len(candidate_ids),
                    "candidate_gold": len(set(candidate_ids) & gs[sid]),
                    "candidate_recall": len(set(candidate_ids) & gs[sid]) / len(gs[sid]),
                    "new_candidate_top20": sorted(set(ids[:20]) & extras),
                    "new_candidate_gold_top20": sorted(hits & extras),
                    "gold_gained_vs_minilm": sorted(hits - set(mini[:20])),
                    "gold_lost_vs_minilm": sorted((set(mini[:20]) & gs[sid]) - set(ids[:20])),
                    "ranking_seconds": elapsed,
                }
            )

    # Phase 1 completes for every question before any query variant model scoring.
    for task in tasks:
        sid = task["survey_id"]
        mini, latency = search.retrieve(task["question"], task["cutoff_date"])
        if baseline is not None and mini != baseline[sid]:
            raise ValueError("MiniLM baseline changed")
        union = sorted(set(mini) | set(qwen.get(sid, [])))
        started = time.perf_counter()
        values, meta, lat = scorer.score(task["question"], union, papers)
        b = rank_candidates(mini, values)
        c = rank_candidates(union, values)
        elapsed = time.perf_counter() - started
        add(sid, "A_minilm", mini, mini, mini, latency["total_seconds"])
        add(sid, "B_ce_minilm", b, mini, mini, 0)
        if qwen:
            add(sid, "C_ce_union", c, union, mini, 0)
        # Fresh forward passes measure latency; shared union scores remain primary.
        extra_pairs = len(mini) + (len(union) if lat["cache_hits"] else 0)
        if scorer.fresh_pairs + scorer.timing_pairs + extra_pairs > scorer.limit:
            raise ValueError("Timing inference bound exceeded")
        scorer.timing_pairs += extra_pairs
        start = time.perf_counter()
        fresh, _ = scorer.scorer.score(
            task["question"], [papers[p]["title"] + "\n\n" + papers[p]["abstract"] for p in mini]
        )
        mini_seconds = time.perf_counter() - start
        union_seconds = lat["model_forward_seconds"]
        if lat["cache_hits"]:
            start = time.perf_counter()
            union_fresh, _ = scorer.scorer.score(
                task["question"],
                [papers[p]["title"] + "\n\n" + papers[p]["abstract"] for p in union],
            )
            union_seconds = time.perf_counter() - start
            if c != rank_candidates(union, dict(zip(union, union_fresh, strict=True))):
                raise ValueError("Union cached ranking mismatch")
        if b != rank_candidates(mini, dict(zip(mini, fresh, strict=True))):
            raise ValueError("Shared score ranking mismatch")
        timings.append(
            {
                "survey_id": sid,
                "phase": "core",
                "retrieval": latency,
                "union_scoring": lat,
                "union_including_audit_seconds": elapsed,
                "minilm_only_fresh_seconds": mini_seconds,
                "union_fresh_seconds": union_seconds,
                "extra_timing_pairs": extra_pairs,
                "cache_latency_is_not_online_latency": True,
            }
        )
        scores_log.extend(
            {
                "survey_id": sid,
                "query_name": "original",
                "arxiv_id": p,
                "score": values[p],
                **meta[p],
            }
            for p in union
        )
        candidate_log.append({"survey_id": sid, "phase": "core", "mini": mini, "union": union})
        data[sid] = {"mini": mini, "union": union}
        print(f"Core {sid}: {len(union)} candidates; local scoring {elapsed:.2f}s", flush=True)
    core = list(all_rows)
    save(
        stage / "core-report.json",
        {
            "summary": {
                v: evaluate_rows([r for r in core if r["gold_view"] == v], gs)
                for v, gs in gold_views.items()
            },
            "per_query": core,
            "timings": timings,
        },
    )
    print("Original-query controls complete; starting query-only ablations.", flush=True)
    for task in tasks:
        if selection and selection["selected_local_arm"] == "B_ce_minilm":
            break
        sid = task["survey_id"]
        pack = packs[sid]
        mini = data[sid]["mini"]
        union = data[sid]["union"]
        rewrite, rlat = search.retrieve(pack["rewrite"], task["cutoff_date"])
        subs = []
        slat = []
        for q in pack["subqueries"]:
            ids, lat = search.retrieve(q, task["cutoff_date"])
            subs.append(ids)
            slat.append(lat)
        rpool = sorted(set(mini) | set(rewrite))
        mpool = sorted(set(mini).union(*map(set, subs)))
        local_universe = sorted(set(rpool) | set(mpool))
        universe = sorted(set(local_universe) | set(union))
        if len(universe) > config["max_candidates_per_query"]:
            raise ValueError("Candidate bound exceeded")
        candidate_log.append(
            {
                "survey_id": sid,
                "phase": "variants",
                "rewrite": rewrite,
                "subqueries": subs,
                "local_universe": local_universe,
                "all_universe": universe,
            }
        )
        tables = {}
        query_map = {
            "original": pack["original"],
            "rewrite": pack["rewrite"],
            "negated": pack["negated"],
            **{f"sub{i}": q for i, q in enumerate(pack["subqueries"])},
        }
        if selection:
            required = {
                "D_mini_rewrite": {"rewrite"},
                "F_mini_multi": {"original", "sub0", "sub1", "sub2"},
                "H_rewrite_candidates": {"original"},
                "I_subquery_candidates": {"original"},
                "J_subquery_candidates_multi": {"original", "sub0", "sub1", "sub2"},
            }[selection["selected_local_arm"]]
            query_map = {k: v for k, v in query_map.items() if k in required}
        for name, q in query_map.items():
            tables[name], meta, lat = scorer.score(q, universe, papers)
            timings.append({"survey_id": sid, "phase": "variants", "query_name": name, **lat})
            scores_log.extend(
                {
                    "survey_id": sid,
                    "query_name": name,
                    "arxiv_id": p,
                    "score": tables[name][p],
                    **meta[p],
                }
                for p in universe
            )
            print(
                f"Variant {sid}/{name}: {len(universe)} candidates, {lat['seconds']:.2f}s",
                flush=True,
            )
        local_multi = (
            multi_scores(tables, local_universe, config["original_weight"])
            if "sub0" in tables
            else {}
        )
        all_multi = multi_scores(tables, universe, config["original_weight"]) if qwen else {}
        arms = {
            "D_mini_rewrite": (mini, tables.get("rewrite", {})),
            "F_mini_multi": (mini, local_multi),
            "H_rewrite_candidates": (rpool, tables.get("original", {})),
            "I_subquery_candidates": (mpool, tables.get("original", {})),
            "J_subquery_candidates_multi": (mpool, local_multi),
        }
        if selection:
            arms = {k: v for k, v in arms.items() if k == selection["selected_local_arm"]}
        if qwen:
            arms.update(
                {
                    "E_union_rewrite": (union, tables["rewrite"]),
                    "N_union_negated": (union, tables["negated"]),
                    "G_union_multi": (union, all_multi),
                }
            )
        for name, (pool, values) in arms.items():
            started = time.perf_counter()
            ids = rank_candidates(pool, values)
            add(sid, name, ids, pool, mini, time.perf_counter() - started)
        timings.append(
            {"survey_id": sid, "phase": "query_retrieval", "rewrite": rlat, "subqueries": slat}
        )
        write_rows(stage / "scores.jsonl", scores_log)
    for name, rows in [
        ("scores", scores_log),
        ("rankings", rankings),
        ("per-query", all_rows),
        ("candidates", candidate_log),
        ("timings", timings),
    ]:
        write_rows(stage / (name + ".jsonl"), rows)
    export_blind(stage, tasks, papers, rankings)
    if not selection:
        write_rows(stage / "direction-negation-probes.jsonl", diagnose(scorer, packs))
    unique_scores = {(r["survey_id"], r["query_name"], r["arxiv_id"]): r for r in scores_log}
    report = {
        "summary": {
            v: evaluate_rows([r for r in all_rows if r["gold_view"] == v], gs)
            for v, gs in gold_views.items()
        },
        "candidate_recall": {
            v: {
                p: sum(
                    r["candidate_recall"]
                    for r in all_rows
                    if r["gold_view"] == v and r["profile"] == p
                )
                / len(tasks)
                for p in {r["profile"] for r in all_rows}
            }
            for v in gold_views
        },
        "fresh_ce_pairs": scorer.fresh_pairs,
        "separate_timing_pairs": scorer.timing_pairs,
        "token_audit": {
            "unique_pairs": len(unique_scores),
            "max_pair_tokens": max(r["pair_tokens"] for r in unique_scores.values()),
            "overflow_pairs": sum(r["windows"] > 1 for r in unique_scores.values()),
            "max_windows": max(r["windows"] for r in unique_scores.values()),
            "lost_document_tokens": 0,
        },
        "config": config,
        "qwen_available": bool(qwen),
        "selection": selection,
        "context": context,
        "limitations": [
            "Bounded candidate pool, not full-corpus retrieval performance.",
            "Training results are exploratory; human blind judgments are pending.",
            "No bounded extra-search loop or answer generation implemented.",
            "CE cache timing, fresh inference and retrieval timing are reported separately.",
        ],
        "files": {p.name: sha256_file(p) for p in stage.iterdir() if p.is_file()},
    }
    save(stage / "report.json", report)
    stage.rename(output)
    return report


def train(
    pilot: Path,
    repaired: Path,
    config_path: Path,
    model: Path,
    mini_model: Path,
    embedding_cache: Path,
    output: Path,
    ce_cache: Path | None = None,
) -> dict:
    """Use the immutable five-question pilot and corrected gold without modifying either."""
    if (output.parent / "selection-lock.json").exists():
        raise FileExistsError("Use a fresh experiment parent; training selection is immutable")
    with offline_only():
        config = json.loads(config_path.read_text(encoding="utf-8"))
        check_config(config)
        papers, tasks, original, _, ranks, _ = load_inputs(pilot)
        correction = _verify(repaired, "report.json")
        gold = {
            v: {
                r["survey_id"]: set(r["gold_ids"])
                for r in read_rows(repaired / f"pilot-{v}-gold.jsonl")
            }
            for v in ("original", "corrected_full", "corrected_in_pool")
        }
        if original != gold["original"]:
            raise ValueError("Original gold mismatch")
        excluded = frozenset(
            json.loads((pilot / "dataset/excluded_survey_ids.json").read_text(encoding="utf-8"))
        )
        chunks = read_rows(pilot / "bundle/chunks.jsonl")
        search = LocalSearch(
            papers,
            chunks,
            np.load(pilot / "bundle/minilm.npy"),
            mini_model,
            embedding_cache,
            excluded,
        )
        sources = {
            str(p): sha256_file(p)
            for p in [
                pilot / "results/report.json",
                pilot / "results/rankings.jsonl",
                pilot / "bundle/manifest.json",
                pilot / "dataset/manifest.json",
                repaired / "report.json",
                config_path,
            ]
        }
        result = experiment(
            tasks,
            papers,
            search,
            {sid: ranks[sid, "S4"] for sid in original},
            gold,
            config,
            model,
            ce_cache or output.parent / "ce-cache",
            output,
            {sid: ranks[sid, "S2"] for sid in original},
            context={
                "split": "train",
                "exploratory": True,
                "source_sha256": sources,
                "pool_includes_all_original_gold": True,
                "full_corpus_result": False,
                "paper_count": len(papers),
                "corrected_gold_outside_pool": {
                    sid: sorted(gs - set(papers)) for sid, gs in gold["corrected_full"].items()
                },
            },
        )
        if any(sha256_file(Path(p)) != h for p, h in sources.items()):
            raise ValueError("Inputs changed")
        # Exact local controls must reproduce the previously corrected original-query experiment.
        for ours, old in [
            ("A_minilm", "S2"),
            ("B_ce_minilm", "R1_minilm_rerank"),
            ("C_ce_union", "R2_dense_union_rerank"),
        ]:
            for view in gold:
                if any(
                    abs(v - correction["summary"][view][old][m]) > 1e-12
                    for m, v in result["summary"][view][ours].items()
                ):
                    raise ValueError("Original control not reproduced")
        selection = min(
            LOCAL_ARMS,
            key=lambda p: (
                -result["summary"]["corrected_full"][p]["recall@20"],
                -result["summary"]["corrected_full"][p]["ndcg@20"],
                p,
            ),
        )
        save(
            output.parent / "selection-lock.json",
            {
                "selected_local_arm": selection,
                "train_report_sha256": sha256_file(output / "report.json"),
                "config_sha256": sha256_file(config_path),
                "query_code_sha256": sha256_file(Path(__file__).with_name("query_variants.py")),
                "criterion": (
                    "Best corrected-full train Recall@20, then nDCG@20, then name; "
                    "always compare A/B on validation"
                ),
                "beats_minilm_train": result["summary"]["corrected_full"][selection]["recall@20"]
                > result["summary"]["corrected_full"]["A_minilm"]["recall@20"],
                "source_hashes": sources,
                "production_changed": False,
            },
        )
        return result


def check_config(config: dict) -> None:
    """Refuse paid/network settings or unbounded execution."""
    if (
        config["network"]
        or config["paid_api"]
        or config["production_changes"]
        or config["depth"] != 100
        or config["subqueries"] != 3
        or config["max_queries"] > 5
        or config["max_candidates_per_query"] > 600
        or config["max_inference_pairs"] > 18000
        or config["original_weight"] != 0.5
        or config["validation_queries"] > 3
        or config["top_k"] != 20
        or config["max_queries"] < 1
        or not config["validation_queries"] >= 1
        or not config["max_candidates_per_query"] >= 100
        or not config["max_inference_pairs"] >= 1
        or not 1 <= config["validation_lexical_per_query_variant"] <= 40
        or config["validation_random_papers"] != 100
        or not 100 <= config["validation_max_papers"] <= 1000
        or not 100 <= config["validation_max_chunks"] <= 5000
    ):
        raise ValueError("Unsupported or unbounded experiment configuration")


def main(argv: list[str] | None = None) -> int:
    """Run the bounded training comparison; validation has its own locked-selection command."""
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("pilot", "repaired", "config", "model", "mini-model", "embedding-cache", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--reuse-ce-cache", type=Path)
    args = parser.parse_args(argv)
    train(
        args.pilot,
        args.repaired,
        args.config,
        args.model,
        args.mini_model,
        args.embedding_cache,
        args.output,
        args.reuse_ce_cache,
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
