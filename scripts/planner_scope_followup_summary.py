"""Offline counts, paired fixture diagnoses and reproducible cost aggregation."""
# ruff: noqa: E402, ANN001, ANN201, ANN202, ANN204, D101, D102, D103, D107

import csv
import json
from collections import defaultdict

from api_cost_quality import save, usage
from planner_scope_followup import OUT, freeze_fixtures


def summarize():
    fixtures = freeze_fixtures()
    all_events, rows, fixed, planning = [], [], [], []
    groups = defaultdict(
        lambda: {
            "runs": 0,
            "failed": 0,
            "accepted_positive": 0,
            "positive": 0,
            "accepted_negative": 0,
            "negative": 0,
            "partial": 0,
            "accepted_partial": 0,
            "scope_without_topic": 0,
            "medical_accepted": 0,
            "cost": 0.0,
            "requests": 0,
        }
    )
    for path in sorted(OUT.glob("*/*/result.json")):
        folder = path.parent
        if folder.parent.name not in {"fixed", "plannedfixed", "planner", "full"}:
            continue
        stage, case, arm, repeat = folder.name.split("-")
        state = json.loads(path.read_text(encoding="utf-8"))
        events = (
            json.loads((folder / "telemetry.json").read_text())
            if (folder / "telemetry.json").exists()
            else []
        )
        cost = usage(events)
        row = {
            "run": folder.name,
            "stage": stage,
            "case": case,
            "arm": arm,
            "repeat": repeat,
            "status": state["status"],
            "cards": len(state["cards"]),
            "topics": len(state["subtopics"]),
            **cost,
        }
        rows.append(row)
        group = groups[f"{stage}:{arm}"]
        group["runs"] += 1
        group["failed"] += state["status"] == "failed"
        group["cost"] += cost["estimated_usd_at_recorded_time"]
        group["requests"] += cost["api_attempts"]
        if stage in {"fixed", "plannedfixed"}:
            for candidate in fixtures["questions"][case]["cases"]:
                pid = candidate["paper"]["arxiv_id"]
                decisions = [d for k, d in state["decisions"].items() if json.loads(k)[1] == pid]
                scope = state["scope_results"].get(pid, {})
                included = any(d["include"] for d in decisions)
                label = candidate["label"]
                group["positive"] += label in {"direct", "partial"}
                group["accepted_positive"] += included and label in {"direct", "partial"}
                group["partial"] += label == "partial"
                group["accepted_partial"] += included and label == "partial"
                group["negative"] += label == "irrelevant"
                group["accepted_negative"] += included and label == "irrelevant"
                group["medical_accepted"] += included and pid == "2501.00619"
                group["scope_without_topic"] += scope.get("status") == "pass" and not included
                fixed.append(
                    {
                        "run": folder.name,
                        "paper": pid,
                        "label": label,
                        "synthetic": candidate["synthetic"],
                        "screened": bool(decisions),
                        "accepted": included,
                        "scope": scope,
                        "diagnostic": state.get("screening_diagnostics", {}).get(pid),
                        "reason": "admitted"
                        if included
                        else "scope_pass_without_topic"
                        if scope.get("status") == "pass"
                        else "scope_uncertain"
                        if scope.get("status") == "uncertain"
                        else "scope_fail"
                        if scope
                        else "not_screened",
                    }
                )
        if stage == "planner":
            planning.append(
                {
                    "run": folder.name,
                    "question": state["config"]["question"],
                    "plan": state["plan_result"],
                    "status": state["status"],
                    "cost": cost,
                }
            )
    for telemetry in sorted(OUT.rglob("telemetry.json")):
        events = json.loads(telemetry.read_text(encoding="utf-8"))
        all_events.extend(events)
        if telemetry.parent.parent.name not in {"fixed", "plannedfixed", "planner", "full"}:
            cost = usage(events)
            rows.append(
                {
                    "run": str(telemetry.parent.relative_to(OUT)),
                    "stage": events[0].get("stage", "reliability") if events else "reliability",
                    "case": "",
                    "arm": "",
                    "repeat": "",
                    "status": "see artifact",
                    "cards": 0,
                    "topics": 0,
                    **cost,
                }
            )
    save(OUT / "cost-details.json", rows)
    if rows:
        with (OUT / "cost-details.csv").open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    save(OUT / "cost-total.json", usage(all_events))
    stages = defaultdict(list)
    for event in all_events:
        schema = event.get("schema", "")
        role = (
            "planning"
            if "PlanDraft" in schema
            else "screening"
            if "Screen" in schema
            else (
                "adjudication"
                if "Adjudication" in schema
                else "audit"
                if schema == "Assessment"
                else "reporting"
            )
        )
        stages[event.get("stage", "unknown") + ":" + role].append(event)
    save(OUT / "api-stages.json", {k: usage(v) for k, v in stages.items()})
    save(OUT / "fixed-comparison.json", fixed)
    save(OUT / "planner-comparison.json", planning)
    save(OUT / "metrics.json", dict(groups))
    print(json.dumps(dict(groups), ensure_ascii=False, indent=2))
    print(json.dumps(usage(all_events), indent=2))


if __name__ == "__main__":
    summarize()
