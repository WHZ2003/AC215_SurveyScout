"""Aggregate the fresh API experiment without making further provider requests."""

# ruff: noqa: E501 -- Markdown report paragraphs and table rows remain single strings.

import argparse
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path
from statistics import mean

from api_cost_quality import ROOT, usage


def main() -> None:
    """Produce CSV, machine-readable aggregates, and a Chinese cost/quality report."""
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT.parent / f"{ROOT.name}_private/results/api-cost-quality-20261111",
    )
    root = parser.parse_args().output.resolve()
    rows, summaries = [], []
    for arm in ["baseline", "off", "improved"]:
        arm_rows = []
        for path in sorted((root / arm).glob("*-metrics.json")):
            record = json.loads(path.read_text(encoding="utf-8"))
            quality_path = root / "quality" / f"{arm}-{record['case']}.json"
            quality = (
                json.loads(quality_path.read_text(encoding="utf-8"))
                if quality_path.exists()
                else {}
            )
            valid = quality.get("status") == "done" and quality.get("claim_id_coverage_valid")
            assessment = quality.get("assessment") or {}
            judged = quality.get("quote_validation", [])
            telemetry = json.loads((root / arm / f"{record['case']}-telemetry.json").read_text())
            row = {
                "variant": arm,
                "case": record["case"],
                "position": record["position"],
                "status": record["status"],
                "cards": record["cards"],
                "research_calls": record["research_cost"]["api_attempts"],
                "maintenance_calls": record["maintenance_cost"]["api_attempts"],
                "judge_calls": quality.get("cost", {}).get("api_attempts", 0),
                "input_tokens": record["research_cost"]["input_tokens"],
                "output_tokens": record["research_cost"]["output_tokens"],
                "cache_hit_tokens": record["research_cost"]["cache_hit_tokens"],
                "research_usd": record["research_cost"]["estimated_usd_at_recorded_time"],
                "maintenance_usd": record["maintenance_cost"]["estimated_usd_at_recorded_time"],
                "judge_usd": quality.get("cost", {}).get("estimated_usd_at_recorded_time", 0),
                "uncached_offpeak_research_usd": (
                    record["research_cost"]["input_tokens"] * 0.15
                    + record["research_cost"]["output_tokens"] * 0.6
                )
                / 1e6,
                "research_seconds": record["research_seconds"],
                "memory_selections": record["memory_selections"],
                "invalid_citation_ids": len(record["invalid_citations"]),
                "removed_citation_ids": len(record["removed_citations"]),
                "quality_status": quality.get("status", "pending"),
                "relevance": assessment.get("relevance") if valid else None,
                "evidence_discipline": assessment.get("evidence_discipline") if valid else None,
                "coverage": assessment.get("coverage") if valid else None,
                "sampled_claims": len(quality.get("input", {}).get("claims_to_assess", [])),
                "supported_with_valid_quote": sum(c["support_with_valid_quote"] for c in judged)
                if valid
                else 0,
                "invalid_judge_quotes": sum(
                    not q["literal_match"] for c in judged for q in c["checks"]
                ),
                "maintenance_status": record["maintenance_status"],
                "attempts_without_usage": usage(telemetry)["attempts_without_usage"],
            }
            rows.append(row)
            arm_rows.append(row)
        if not arm_rows:
            continue
        total_claims = sum(r["sampled_claims"] for r in arm_rows)
        supported = sum(r["supported_with_valid_quote"] for r in arm_rows)
        summary = {
            "variant": arm,
            "reports": len(arm_rows),
            "statuses": dict(Counter(r["status"] for r in arm_rows)),
            "maintenance_statuses": dict(
                Counter(r["maintenance_status"] or "disabled" for r in arm_rows)
            ),
            "quality_statuses": dict(Counter(r["quality_status"] for r in arm_rows)),
            "sampled_claims": total_claims,
            "supported_with_valid_quote": supported,
            "sampled_supported_fraction": supported / total_claims if total_claims else None,
        }
        for key in [
            "research_calls",
            "maintenance_calls",
            "judge_calls",
            "input_tokens",
            "output_tokens",
            "cache_hit_tokens",
            "research_usd",
            "maintenance_usd",
            "judge_usd",
            "uncached_offpeak_research_usd",
            "memory_selections",
            "invalid_citation_ids",
            "removed_citation_ids",
            "invalid_judge_quotes",
            "attempts_without_usage",
        ]:
            summary[key] = sum(r[key] for r in arm_rows)
        for key in ["relevance", "evidence_discipline", "coverage"]:
            values = [r[key] for r in arm_rows if r[key] is not None]
            summary[key + "_mean"] = mean(values) if values else None
        summary["product_usd"] = summary["research_usd"] + summary["maintenance_usd"]
        summary["total_testing_usd"] = summary["product_usd"] + summary["judge_usd"]
        summary["first_question_mean_product_usd"] = mean(
            r["research_usd"] + r["maintenance_usd"] for r in arm_rows if r["position"] == 1
        )
        followups = [r for r in arm_rows if r["position"] == 2]
        summary["followup_mean_product_usd"] = (
            mean(r["research_usd"] + r["maintenance_usd"] for r in followups) if followups else None
        )
        summaries.append(summary)
    if len(rows) != 18 or any(r["quality_status"] == "pending" for r in rows):
        raise ValueError(
            f"Incomplete experiment: {len(rows)} reports; finish pending quality calls"
        )
    all_calls = sum(
        s["research_calls"] + s["maintenance_calls"] + s["judge_calls"] for s in summaries
    )
    total_cost = sum(s["total_testing_usd"] for s in summaries)
    (root / "summary.json").write_text(
        json.dumps(
            {
                "arms": summaries,
                "total_api_attempts": all_calls,
                "total_testing_estimated_usd": total_cost,
                "price_type": "cache-aware tariff estimate, not invoice",
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    with (root / "per-run.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    names = {"baseline": "旧版 milestone2", "off": "关闭记忆", "improved": "改进版"}
    lines = [
        "# 本轮真实 API 成本与质量测试",
        "",
        "日期：2026-11-11。新建独立实验目录，没有复用之前 issue4 的报告或项目记忆，也没有修改生产实现或推送 GitHub。",
        "",
        "本轮使用同一份 1000 篇 arXiv 摘要语料、同一 MiniLM 索引、同一 deepseek-flash 模型，对长上下文、RAG 证据忠实性、图神经网络三个主题分别连续问两道相关问题。三组各 6 次研究，共 18 次；后一道问题与前一道共享本组本主题的项目记忆。旧版源码固定为 d7ed2d4。",
        "",
        f"全部测试合计 {all_calls} 次实际模型请求（包括重试、知识整理和质量评审），按返回 token、缓存和请求时间估算约 **${total_cost:.6f}**。这是费率估算，不是账户实际扣款查询。",
        "",
        "## 成本对照",
        "",
        "| 模式 | 完成/总任务 | 研究请求 | 整理请求 | 研究输入/输出 token | 缓存命中 token | 研究费用估算 | 整理费用估算 | 产品合计 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for s in summaries:
        lines.append(
            f"| {names[s['variant']]} | {s['statuses'].get('done', 0)}/{s['reports']} | {s['research_calls']} | {s['maintenance_calls']} | {s['input_tokens']:,}/{s['output_tokens']:,} | {s['cache_hit_tokens']:,} | ${s['research_usd']:.6f} | ${s['maintenance_usd']:.6f} | ${s['product_usd']:.6f} |"
        )
    lines += [
        "",
        "质量评审是实验开销，单独计算，不混进产品运行费用：",
        "",
        "| 模式 | 评审请求 | 评审费用估算 | 无缓存、非高峰研究参考费用 |",
        "|---|---:|---:|---:|",
    ]
    for s in summaries:
        lines.append(
            f"| {names[s['variant']]} | {s['judge_calls']} | ${s['judge_usd']:.6f} | ${s['uncached_offpeak_research_usd']:.6f} |"
        )
    lines += [
        "",
        "使用 [DeepSeek 官方价格](https://api-docs.deepseek.com/quick_start/pricing/)（2026-11-11 查验）：Flash 非高峰每百万 token 缓存命中输入 $0.003、未命中输入 $0.15、输出 $0.60；高峰价格乘二。逐请求按 UTC 时间估算，高峰工作日 01–04/06–10 UTC；本测试日按普通工作日处理。若请求没有返回 usage，未知费用不会被伪造为已知值。缓存状态受共享账号及请求先后影响，因此另列不考虑缓存的参考成本。",
        "",
        "## 质量对照",
        "",
        "每份报告先由代码抽取最多 5 条句子，优先包含数字、比较或效果论断，并轮流覆盖不同章节；之后才交给不知道实验组名字的评审模型。模型给出论断标签和原始摘要引文，程序再逐字核对引文和论文 ID。只有模型判为 supported 且每条支持引文都能定位，才计入下面的支持项。",
        "",
        "| 模式 | 相关性均分 /5 | 证据审慎性 /5 | 问题覆盖 /5 | 抽样论断有可定位引文支持 | 无效评审引文 | 无效报告引用 ID |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for s in summaries:
        lines.append(
            f"| {names[s['variant']]} | {s['relevance_mean']:.2f} | {s['evidence_discipline_mean']:.2f} | {s['coverage_mean']:.2f} | {s['supported_with_valid_quote']}/{s['sampled_claims']} ({100 * s['sampled_supported_fraction']:.1f}%) | {s['invalid_judge_quotes']} | {s['invalid_citation_ids']} |"
        )
    baseline, improved = summaries[0], summaries[2]
    overhead = (improved["product_usd"] / baseline["product_usd"] - 1) * 100
    research_overhead = (improved["research_usd"] / baseline["research_usd"] - 1) * 100
    lines += [
        "",
        "## 本轮该怎样解读",
        "",
        f"改进版抽样支持项 {improved['supported_with_valid_quote']}/{improved['sampled_claims']}，旧版 {baseline['supported_with_valid_quote']}/{baseline['sampled_claims']}；但研究费用高约 {research_overhead:.1f}%，加入知识整理后产品费用高约 {overhead:.1f}%。",
        f"改进版相关性均分 {improved['relevance_mean']:.2f}、覆盖均分 {improved['coverage_mean']:.2f}，旧版分别为 {baseline['relevance_mean']:.2f}、{baseline['coverage_mean']:.2f}。因此只能说这次抽样中有可定位证据支持的论断比例增加，不能说总体回答质量全面提高，更不能说已经省钱。",
        "改进版最后一个图学习问题只接受了 1 篇论文；其他任务接受的论文数量也不完全一样。更多 supported 标签不自动等于更充分的研究覆盖，逐次 cards 和 coverage 见 CSV。所有研究和整理都完成，但没有为了改进分数再修改生产代码或重跑挑选结果。",
    ]
    lines += [
        "",
        "这些分数是**模型辅助的摘要支持度评测，不是人工核验的事实准确率**。逐字引文存在只能证明引用可定位，不能独立证明推理有效。unsupported、部分支持和摘要无法验证的标签均保留，不等同于一律判为错误。",
        "",
        "## 预算、失败与复现",
        "",
        "每次研究使用相同上限：1 个搜索轮次、每次检索 3 篇、最多 4 张卡片、20 次逻辑 LLM 调用、30 次 API 尝试，输入预算为 24,000 的保守字节估计。改进版的整理另限 3 次尝试和 24,000 预算。每份质量评审最多 2 次请求。",
        "",
    ]
    for s in summaries:
        lines.append(
            f"- {names[s['variant']]}：研究状态 {s['statuses']}；整理状态 {s['maintenance_statuses']}；质量评审状态 {s['quality_statuses']}；没有 usage 的尝试 {s['attempts_without_usage']}；报告生成器移除的引用 ID 数 {s['removed_citation_ids']}。"
        )
    lines += [
        "",
        "不能根据这一次三主题实验就断言某个版本稳定更便宜或科学质量更高。每个问题每组只跑一次，计划、检索和生成具有随机性；也没有覆盖全部 30 个语料主题。首次问题和后续问题不同，不能把两者的费用差全部归因于记忆。评审仍使用同一提供商模型，存在共同偏差。本轮避免改动运行代码来追求更好分数，失败/partial 不从表中删除。",
        "",
        "生产 Library 工具函数在进程内调用；模型调用使用真实外部 HTTP API。没有额外测量浏览器或 MCP HTTP 网络延迟，耗时只适合检查本次运行，不作为严谨的部署延迟 benchmark。",
        "",
        "## 文件",
        "",
        "- `summary.json`：三组汇总及全部测试费用。",
        "- `per-run.csv`：18 次研究的成本、质量、状态与记忆选择数。",
        "- `protocol.json`：问题、统一预算、评审标准与费率依据。",
        "- `baseline/`、`off/`、`improved/`：实际报告、上下文、请求 telemetry、整理结果和代码/语料指纹。",
        "- `quality/`：18 份盲评输入、标签、引文检查及评审调用成本。",
        "- `verification.json`：数量、语料一致性、用量一致性和输出密钥检查。",
        "",
        "复现脚本：`scripts/api_cost_quality.py research --variant baseline|off|improved --output <新目录>`；三组完成后运行 `judge --output <目录>`，再运行 `scripts/api_cost_quality_summary.py --output <目录>`。已有结果会跳过，不会默默重复扣费；需要新实验时使用新目录。",
        "",
    ]
    (root / "README.md").write_text("\n".join(lines), encoding="utf-8")
    (root / "evaluation-script-hashes.json").write_text(
        json.dumps(
            {
                p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                for p in [ROOT / "scripts/api_cost_quality.py", Path(__file__)]
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(
        json.dumps(
            {"total_api_attempts": all_calls, "estimated_usd": total_cost, "reports": len(rows)}
        )
    )


if __name__ == "__main__":
    main()
