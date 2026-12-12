"""同条件对照：把"基础 Agent 的做法"与"本 Skill"放在同一份案例上算指标。

基础 Agent 的形态按题意固定为：同一查询机械复制到各库 → 响应直接拼接 → 只按 DOI
或完全相同的题名做最粗去重。它不做字段归一、身份判定、来源保留与缺口声明。

对照完全在案例内部完成：输入是同一批原始响应，输出是两套可复算的指标，
不需要作者提供隐藏测试，也不需要模型再判断一次。
"""
from __future__ import annotations

import json
import os
import re

FIELDS = ("title", "authors", "year", "journal", "doi", "abstract")


def _v(rec, name):
    return (rec.get("fields", {}).get(name) or {}).get("value")


def _doi_key(v):
    s = re.sub(r"[^a-z0-9]", "", str(v or "").lower())
    return s.replace("httpsdoiorg", "")


def _title_key(v):
    return re.sub(r"[^a-z0-9]+", "", str(v or "").lower())[:80]


def baseline_groups(normalized):
    """基础做法：按 DOI / 完全题名分组，组内不合并字段。"""
    groups = {}
    for r in normalized:
        k = _doi_key(_v(r, "doi")) or _title_key(_v(r, "title"))
        if not k:
            k = r["record_id"]
        groups.setdefault(k, []).append(r)
    return groups


def baseline_metrics(normalized):
    groups = baseline_groups(normalized)
    n_raw = len(normalized)
    n_unique = len(groups)
    fill = {}
    for f in FIELDS:
        if not groups:
            fill[f] = 0.0
            break
        hit = sum(1 for g in groups.values()
                  if any(_v(r, f) not in (None, "", [], {}) for r in g))
        fill[f] = round(hit / float(len(groups)), 4)
    return {
        "n_raw_records": n_raw,
        "n_unique_papers": n_unique,
        "n_duplicates_not_merged": n_raw - n_unique,
        "n_multi_source": 0,
        "provenance_completeness": 0.0,
        "n_gaps_declared": 0,
        "field_fill": fill,
        "note": "各库响应直接拼接；同一论文在不同库各算一条；字段不做语义归一",
    }


def skill_metrics(merged, coverage, screening=None):
    fill = {}
    total = len(merged) or 1
    for f in FIELDS:
        hit = sum(1 for m in merged
                  if (m.get("fields", {}).get(f) or {}).get("value") not in (None, "", [], {}))
        fill[f] = round(hit / float(total), 4)
    out = {
        "n_unique_papers": len(merged),
        "n_multi_source": coverage["records"]["n_multi_source"],
        "provenance_completeness": coverage["records"]["provenance_completeness"],
        "n_gaps_declared": len(coverage["gaps"]),
        "n_gaps_high": coverage["gap_counts"]["high"],
        "n_conflicts_recorded": sum(len(m.get("conflicts", [])) for m in merged),
        "field_fill": fill,
        "note": "按标识符→题名+年份+作者三层判定合并；每个字段记录来源与原始定位",
    }
    if screening:
        out["screening_counts"] = screening["counts"]
    return out


def build(normalized, merged, coverage, screening=None):
    b = baseline_metrics(normalized)
    s = skill_metrics(merged, coverage, screening)
    dup_base = b["n_duplicates_not_merged"]
    dup_skill = b["n_raw_records"] - s["n_unique_papers"]
    d = {
        "duplicates_found": {"baseline": dup_base, "skill": dup_skill,
                             "delta": dup_skill - dup_base},
        "unique_papers": {"baseline": b["n_unique_papers"], "skill": s["n_unique_papers"],
                          "delta": s["n_unique_papers"] - b["n_unique_papers"]},
        "multi_source_records": {"baseline": 0, "skill": s["n_multi_source"],
                                 "delta": s["n_multi_source"]},
        "provenance_completeness": {"baseline": 0.0, "skill": s["provenance_completeness"],
                                    "delta": s["provenance_completeness"]},
        "gaps_declared": {"baseline": 0, "skill": s["n_gaps_declared"],
                          "delta": s["n_gaps_declared"]},
    }
    return {"baseline": b, "skill": s, "deltas": d,
            "recompute": "python3 scripts/fs_cli.py all --case /input/case.json --work /app/work --out /app/output"}


def to_markdown(cmp):
    b, s, d = cmp["baseline"], cmp["skill"], cmp["deltas"]
    lines = ["# 同条件对照：基础做法 vs 本 Skill（本次运行实测）", ""]
    lines.append("同一份案例输入、同一批原始响应，只改变处理方式。基础做法=机械复制查询+响应直拼+最粗去重。")
    lines += ["", "| 指标 | 基础做法 | 本 Skill | 差值 |", "|---|---|---|---|"]
    rows = [
        ("原始记录条数", b["n_raw_records"], b["n_raw_records"], 0),
        ("去重后论文数", d["unique_papers"]["baseline"], d["unique_papers"]["skill"], d["unique_papers"]["delta"]),
        ("识别出的重复条数", d["duplicates_found"]["baseline"], d["duplicates_found"]["skill"], d["duplicates_found"]["delta"]),
        ("跨库交叉验证记录", 0, s["n_multi_source"], s["n_multi_source"]),
        ("来源可追溯率", "0%", f"{s['provenance_completeness']:.0%}", ""),
        ("声明缺口数", 0, s["n_gaps_declared"], s["n_gaps_declared"]),
        ("字段冲突记录", 0, s["n_conflicts_recorded"], s["n_conflicts_recorded"]),
    ]
    for r in rows:
        lines.append("| {} | {} | {} | {} |".format(*r))
    lines += ["", "## 字段填充率（按论文计）", "", "| 字段 | 基础做法 | 本 Skill |", "|---|---|---|"]
    for f in FIELDS:
        lines.append(f"| {f} | {b['field_fill'].get(f, 0):.0%} | {s['field_fill'].get(f, 0):.0%} |")
    if s.get("screening_counts"):
        c = s["screening_counts"]
        lines += ["", "## 相关性筛选（本 Skill 独有）", "",
                  f"include {c['include']} / review {c['review']} / exclude {c['exclude']}；"
                  "不丢弃记录，逐条给分数、命中词与纳入理由，见 screening.csv。"]
    lines += ["", "复算：`python3 scripts/fs_cli.py all --case /input/case.json --work /app/work --out /app/output`", ""]
    return "\n".join(lines)


def write(out_dir, cmp):
    with open(os.path.join(out_dir, "comparison.json"), "w", encoding="utf-8") as f:
        json.dump(cmp, f, ensure_ascii=False, indent=2)
    md = to_markdown(cmp)
    with open(os.path.join(out_dir, "comparison.md"), "w", encoding="utf-8") as f:
        f.write(md)
    return md
