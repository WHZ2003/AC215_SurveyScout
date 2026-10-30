"""Version citation-ID repairs and rescore frozen rankings without embedding or API calls."""

import argparse
import json
import re
import shutil
import socket
import sqlite3
import unicodedata
from collections import Counter, defaultdict
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from surveyscout_common.evaluation import metrics, read_benchmark
from surveyscout_common.experiment import read_rows, write_rows
from surveyscout_common.manifest import sha256_file
from surveyscout_common.retrieval import Filter

KS = (10, 20, 50, 100)


def canonical_id(value: str | None) -> str | None:
    """Use the original release's arXiv ID syntax and version removal."""
    value = (value or "").strip()
    value = re.sub(r"^https?://(?:export\.)?arxiv\.org/(?:abs|pdf)/", "", value)
    value = re.sub(r"^arxiv:", "", value, flags=re.I)
    value = re.sub(r"\.pdf$", "", value)
    value = re.sub(r"v\d+$", "", value)
    return value if re.fullmatch(r"(?:\d{4}\.\d{4,5}|[a-zA-Z.-]+/\d{7})", value) else None


def title_key(title: str) -> str:
    """Normalize Unicode, case, spacing and punctuation, without fuzzy or semantic matching."""
    return "".join(c for c in unicodedata.normalize("NFKC", title).casefold() if c.isalnum())


def title_index(papers: dict[str, dict]) -> dict[str, list[str]]:
    """Index the entire source corpus, so duplicates outside the pilot remain ambiguous."""
    index = defaultdict(list)
    for pid, paper in papers.items():
        index[title_key(paper["title"])].append(pid)
    return dict(index)


def resolve(ref: dict, papers: dict[str, dict], index: dict[str, list[str]]) -> dict:
    """Trust valid explicit IDs; only accept long, unique exact normalized title fallbacks."""
    pid = canonical_id(ref.get("arxiv_id"))
    if pid:
        return {"paper_id": pid, "method": "explicit_id", "status": "resolved"}
    title = ref.get("title") or ""
    key = title_key(title)
    candidates = index.get(key, []) if key else []
    detail = {"method": "normalized_title", "candidate_ids": sorted(candidates)}
    if not candidates:
        return {**detail, "status": "unmatched_title"}
    if len(candidates) != 1:
        return {**detail, "status": "ambiguous_title_review"}
    # Bibliography extraction can remove every space; count words in the matched corpus title.
    corpus_title = papers[candidates[0]]["title"]
    if len(key) < 30 or len(re.findall(r"[^\W_]+", corpus_title, re.UNICODE)) < 5:
        return {**detail, "status": "short_title_review"}
    pid = candidates[0]
    year = ref.get("year")
    if year is not None and (
        not str(year).isdigit() or abs(int(year) - int(papers[pid]["published"][:4])) > 1
    ):
        return {**detail, "status": "year_conflict_review"}
    return {**detail, "paper_id": pid, "status": "resolved"}


def repair_survey(
    survey: dict,
    refs: list[dict],
    original: set[str],
    papers: dict[str, dict],
    index: dict[str, list[str]],
    excluded: frozenset[str],
) -> tuple[set[str], list[dict]]:
    """Reproduce ID-only gold first, then add eligible title matches with per-reference evidence."""
    filters = Filter(survey["cutoff_date"], excluded)
    legacy = {
        pid
        for ref in refs
        if (pid := canonical_id(ref.get("arxiv_id"))) in papers and filters.accepts(papers[pid])
    }
    if legacy != original:
        raise ValueError(f"Original gold cannot be reproduced: {survey['id']}")
    corrected, audit = set(original), []
    for position, ref in enumerate(refs):
        result = resolve(ref, papers, index)
        pid = result.get("paper_id")
        if pid:
            if pid not in papers:
                result["status"] = "outside_corpus"
            elif not filters.accepts(papers[pid]):
                result["status"] = "ineligible_date_or_survey"
            else:
                result["status"] = "already_gold" if pid in original else "added"
                corrected.add(pid)
            if pid in papers:
                result["paper"] = papers[pid]
        audit.append(
            {"survey_id": survey["id"], "reference_index": position, "reference": ref, **result}
        )
    return corrected, audit


def _json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _verify(folder: Path, name: str = "manifest.json") -> dict:
    result = json.loads((folder / name).read_text(encoding="utf-8"))
    for relative, digest in result["files"].items():
        path = (folder / relative).resolve()
        if not path.is_relative_to(folder.resolve()) or sha256_file(path) != digest:
            raise ValueError(f"Input checksum mismatch: {relative}")
    return result


def _rankings(pilot: Path, tasks: list[dict], old_gold: dict[str, set[str]]) -> tuple:
    base = _verify(pilot / "results", "report.json")
    rerank = _verify(pilot / "rerank-minilm-l6-v2", "report.json")
    dataset_hash = sha256_file(pilot / "dataset/manifest.json")
    bundle = json.loads((pilot / "bundle/manifest.json").read_text())
    if (
        base["dataset_manifest_sha256"] != dataset_hash
        or rerank["dataset_manifest_sha256"] != dataset_hash
        or rerank["source_report_sha256"] != sha256_file(pilot / "results/report.json")
        or base["bundle_version"] != bundle["version_id"]
        or rerank["bundle_version"] != bundle["version_id"]
        or bundle["files"]["papers.jsonl"] != sha256_file(pilot / "bundle/papers.jsonl")
    ):
        raise ValueError("Cached experiment provenance mismatch")
    rankings = {}
    for path in [pilot / "results/rankings.jsonl", pilot / "rerank-minilm-l6-v2/rankings.jsonl"]:
        for row in read_rows(path):
            profile = row["profile"]
            if profile == "raw_routes":
                continue
            ids = row.get("paper_ids")
            if ids is None:
                ids = [h["arxiv_id"] for h in row["hits"]]
            for k in (row["k"],) if "k" in row else KS:
                key = (row["survey_id"], profile, k)
                if key in rankings and rankings[key] != ids[:k]:
                    raise ValueError("Conflicting cached rankings")
                if len(ids) < k or len(ids) != len(set(ids)):
                    raise ValueError("Incomplete or duplicate ranking")
                rankings[key] = ids[:k]
    expected = {(t["survey_id"], p, k) for t in tasks for p in rerank["summary"] for k in KS}
    if set(rankings) != expected:
        raise ValueError("Cached ranking query/profile/k mismatch")
    old = _score(rankings, old_gold)
    for profile, values in rerank["summary"].items():
        if any(abs(old[profile][metric] - v) > 1e-12 for metric, v in values.items()):
            raise ValueError("Original metrics cannot be reproduced")
    return rankings, rerank["summary"]


def _score(rankings: dict, gold: dict[str, set[str]]) -> dict:
    values = defaultdict(lambda: defaultdict(list))
    for (sid, profile, k), ids in rankings.items():
        for metric, value in metrics(ids, gold[sid], (k,)).items():
            values[profile][metric].append(value)
    return {p: {m: sum(v) / len(v) for m, v in ms.items()} for p, ms in values.items()}


def run(pilot: Path, release: Path, corpus: Path, references: Path, output: Path) -> dict:
    """Create an immutable evaluation overlay for all frozen surveys; rescore cached pilot only."""
    stage = output.with_name(output.name + ".building")
    if output.exists() or stage.exists():
        raise FileExistsError("Choose a fresh output path")
    with ExitStack() as stack:
        for owner, attr in [
            (socket, "create_connection"),
            (socket.socket, "connect"),
            (socket.socket, "connect_ex"),
        ]:
            stack.enter_context(
                patch.object(owner, attr, side_effect=RuntimeError("Network disabled"))
            )
        manifest = _verify(release)
        surveys = {r["id"]: r for r in read_rows(release / "audit/surveys.jsonl")}
        splits = json.loads((release / "splits.json").read_text())
        old_gold, split_gold = {}, {}
        for split in splits:
            _, gs, excluded = read_benchmark(release, split)
            old_gold.update(gs)
            split_gold[split] = gs
        if set(old_gold) != set(surveys):
            raise ValueError("Survey audit and frozen gold differ")
        corpus_hash = sha256_file(corpus)
        with sqlite3.connect(corpus.resolve().as_uri() + "?mode=ro", uri=True) as db:
            db.row_factory = sqlite3.Row
            source = json.loads(
                db.execute("SELECT value FROM metadata WHERE key='manifest'").fetchone()[0]
            )
            if source["source_sha256"] != manifest["corpus_source_sha256"] or any(
                source["config"][k] != manifest["config"][k]
                for k in ("categories", "corpus_start", "corpus_end")
            ):
                raise ValueError("Corpus differs from source release")
            papers = {
                r["id"]: {
                    "arxiv_id": r["id"],
                    "title": r["title"],
                    "published": r["published"],
                    "updated": r["updated"],
                }
                for r in db.execute("SELECT id,title,published,updated FROM papers")
            }
        if len(papers) != manifest["corpus_rows"]:
            raise ValueError("Corpus count mismatch")
        index = title_index(papers)
        corrected, audit, changes, ref_hashes = {}, [], [], {}
        for sid, survey in surveys.items():
            path = references / (sid.replace("/", "_") + ".json")
            digest = sha256_file(path)
            if digest != survey["reference_sha256"]:
                raise ValueError(f"Reference snapshot changed: {sid}")
            ref_hashes[str(path)] = digest
            refs = json.loads(path.read_text(encoding="utf-8"))
            if refs.get("complete") is not True or refs.get("survey_id") != sid:
                raise ValueError("Incomplete reference snapshot")
            corrected[sid], detail = repair_survey(
                survey, refs["references"], old_gold[sid], papers, index, excluded
            )
            audit.extend(detail)
            changes.append(
                {
                    "survey_id": sid,
                    "original_count": len(old_gold[sid]),
                    "corrected_count": len(corrected[sid]),
                    "added_ids": sorted(corrected[sid] - old_gold[sid]),
                }
            )
        tasks, pilot_old, pilot_excluded = read_benchmark(pilot / "dataset", "train")
        if pilot_excluded != excluded or any(pilot_old[sid] != old_gold[sid] for sid in pilot_old):
            raise ValueError("Pilot and source release differ")
        rankings, original_summary = _rankings(pilot, tasks, pilot_old)
        pool = {p["arxiv_id"] for p in read_rows(pilot / "bundle/papers.jsonl")}
        for task in tasks:
            sid = task["survey_id"]
            if (
                task["question"] != surveys[sid]["question"]
                or task["cutoff_date"] != surveys[sid]["cutoff_date"]
            ):
                raise ValueError("Pilot task differs from source")
            filters = Filter(task["cutoff_date"], excluded)
            if any(
                pid not in pool or not filters.accepts(papers[pid])
                for (query, _, _), ids in rankings.items()
                if query == sid
                for pid in ids
            ):
                raise ValueError("Ineligible cached ranking")
        gold_views = {
            "original": pilot_old,
            "corrected_full": {sid: corrected[sid] for sid in pilot_old},
            "corrected_in_pool": {sid: corrected[sid] & pool for sid in pilot_old},
        }
        summaries = {name: _score(rankings, gs) for name, gs in gold_views.items()}
        summaries["original"] = original_summary
        pilot_rows = []
        for task in tasks:
            sid = task["survey_id"]
            row = next(c.copy() for c in changes if c["survey_id"] == sid)
            row.update(
                {
                    "added_in_pool": sorted((corrected[sid] - old_gold[sid]) & pool),
                    "added_outside_pool": sorted(corrected[sid] - pool),
                    "pool_coverage": len(corrected[sid] & pool) / len(corrected[sid]),
                    "metrics": {
                        view: {
                            p: metrics(rankings[sid, p, 20], gs[sid], (20,))
                            for p in original_summary
                        }
                        for view, gs in gold_views.items()
                    },
                    "hits20": {
                        view: {
                            p: len(set(rankings[sid, p, 20]) & gs[sid]) for p in original_summary
                        }
                        for view, gs in gold_views.items()
                    },
                }
            )
            pilot_rows.append(row)
        stage.mkdir(parents=True)
        for split, gs in split_gold.items():
            for view in ("original", "corrected"):
                (stage / view / split).mkdir(parents=True)
            shutil.copyfile(
                release / f"evaluation/{split}/gold.jsonl",
                stage / "original" / split / "gold.jsonl",
            )
            write_rows(
                stage / "corrected" / split / "gold.jsonl",
                [{"survey_id": sid, "gold_ids": sorted(corrected[sid])} for sid in gs],
            )
        for view, gs in gold_views.items():
            write_rows(
                stage / f"pilot-{view}-gold.jsonl",
                [{"survey_id": sid, "gold_ids": sorted(g)} for sid, g in gs.items()],
            )
        write_rows(stage / "mapping-audit.jsonl", audit)
        write_rows(stage / "changes.jsonl", changes)
        write_rows(stage / "pilot-per-query.jsonl", pilot_rows)
        report = {
            "kind": "citation-gold-overlay-fixed-rankings",
            "network_disabled": True,
            "paid_api_calls": 0,
            "policy": (
                "Explicit IDs preserved; fallback requires unique full-corpus NFKC/casefold/alnum "
                "title, >=30 characters and >=5 corpus-title tokens; year within 1 if provided; "
                "original strict dates and survey exclusions. No fuzzy/semantic matches."
            ),
            "source_sha256": {
                str(p): sha256_file(p)
                for p in [
                    release / "manifest.json",
                    corpus,
                    pilot / "dataset/manifest.json",
                    pilot / "bundle/manifest.json",
                    pilot / "bundle/papers.jsonl",
                    pilot / "results/report.json",
                    pilot / "results/rankings.jsonl",
                    pilot / "rerank-minilm-l6-v2/report.json",
                    pilot / "rerank-minilm-l6-v2/rankings.jsonl",
                ]
            },
            "reference_sha256": ref_hashes,
            "implementation_sha256": sha256_file(Path(__file__)),
            "surveys_audited": len(surveys),
            "reference_rows": len(audit),
            "status_counts": dict(Counter(r["status"] for r in audit)),
            "original_gold_pairs": sum(map(len, old_gold.values())),
            "corrected_gold_pairs": sum(map(len, corrected.values())),
            "changes": changes,
            "pilot": pilot_rows,
            "summary": summaries,
            "additions_evidence": [r for r in audit if r["status"] == "added"],
            "limitations": [
                "Evaluation overlay only; training pairs, splits and source gold stay unchanged.",
                "Only five training queries have cached rankings; no new retrieval or embedding.",
                "Full gold includes papers outside the fixed pool; in-pool view is conditional.",
                "Unresolved/ambiguous/short titles need review; citation recovery is incomplete.",
                "Citation labels remain different from exhaustive relevance judgments.",
            ],
            "files": {
                p.relative_to(stage).as_posix(): sha256_file(p)
                for p in stage.rglob("*")
                if p.is_file()
            },
        }
        if report["source_sha256"][str(corpus)] != corpus_hash:
            raise ValueError("Corpus changed during audit")
        _verify(release)
        _json(stage / "report.json", report)
        stage.rename(output)
        return report


def main(argv: list[str] | None = None) -> int:
    """Repair a frozen release's citation mapping and rescore existing pilot rankings."""
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("pilot", "release", "corpus", "references", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args(argv)
    report = run(args.pilot, args.release, args.corpus, args.references, args.output)
    print(
        json.dumps(
            {
                k: report[k]
                for k in (
                    "surveys_audited",
                    "original_gold_pairs",
                    "corrected_gold_pairs",
                    "summary",
                )
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
