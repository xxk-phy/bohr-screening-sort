#!/usr/bin/env python3
"""对照实验：把"基础 Agent 的做法"（多库各查一次、响应直接拼接）与本 Skill 的结果
放在同一份输入上比较，产出可复核的 compare.md。

用法：
        python3 scripts/compare.py --work /app/work --out /app/output
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def load(p, default=None):
    if not os.path.exists(p):
        return default
    with open(p, "r", encoding="utf-8") as f:
        return json.load(f)


def build_baseline(normalized):
    """基础 Agent 形态：不去重、不归一、不留来源，只把各库返回堆成一张表。"""
    rows = []
    for r in normalized:
        f = r["fields"]
        rows.append({
            "title": (f.get("title") or {}).get("value"),
            "authors": (f.get("authors") or {}).get("value"),
            "year": (f.get("year") or {}).get("value"),
            "journal": (f.get("journal") or {}).get("value"),
            "doi": (f.get("doi") or {}).get("value"),
            "abstract": (f.get("abstract") or {}).get("value"),
        })
    return {"records": rows, "n_records": len(rows), "dedup": "none",
            "provenance": "none", "gaps": "none"}


def metrics(records, key_title="title", key_doi="doi"):
    n = len(records)
    if n == 0:
        return {"n": 0, "field_fill": {}, "duplicate_rate": 0, "n_unique_doi": 0}
    keys = []
    dois = []
    for x in records:
        d = str(x.get(key_doi) or "").strip().lower()
        t = (x.get(key_title) or "").strip().lower().rstrip(".")
        if d:
            dois.append(d)
        keys.append(d or ("t:" + t))
    uniq = len(set(k for k in keys if k and k != "t:"))
    dup = round(1 - uniq / n, 3) if n else 0
    fill = {}
    for f in ("title", "authors", "year", "journal", "doi", "abstract"):
        fill[f] = round(sum(1 for x in records if x.get(f) not in (None, "", [], {})) / n, 3)
    return {"n": n, "n_unique_doi": len(set(dois)), "n_unique_key": uniq,
            "duplicate_rate": dup, "field_fill": fill}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--out", default="/app/output")
    a = ap.parse_args()

    normalized = load(os.path.join(a.work, "normalized.json"), []) or []
    merged = load(os.path.join(a.work, "merged.json"), []) or []
    coverage = load(os.path.join(a.work, "coverage.json"), {}) or {}
    result = load(os.path.join(a.out, "result.json"), {}) or {}

    base = build_baseline(normalized)
    bpath = os.path.join(a.out, "baseline_naive.json")
    with open(bpath, "w", encoding="utf-8") as f:
        json.dump(base, f, ensure_ascii=False, indent=2)

    bm = metrics(base["records"])
    om = metrics([{k: v for k, v in r.items() if not k.startswith("_")}
                  for r in result.get("results", [])])

    prov = coverage.get("records", {}).get("provenance_completeness", 0)
    gaps = coverage.get("gap_counts", {})
    n_single = coverage.get("records", {}).get("n_single_source", 0)

    lines = []
    lines.append("# 对照实验：基础 Agent vs 本 Skill\n")
    lines.append("同一份案例输入、同一批来源响应。基础 Agent 的做法是「每个库各查一次、把响应直接拼接」，")
    lines.append("本 Skill 按 归一→身份判定→合并→覆盖统计 的链路处理。所有数字都可由 work/ 与 output/ 下的 JSON 复算。\n")
    lines.append("| 指标 | 基础 Agent（拼接） | 本 Skill（联合检索） | 差异 |")
    lines.append("|---|---|---|---|")
    lines.append(f"| 记录条数 | {bm['n']} | {om['n']} | 去重后减少 {bm['n'] - om['n']} 条重复 |")
    lines.append(f"| 去重后唯一论文（DOI 口径） | {bm.get('n_unique_doi', 0)} | {om.get('n_unique_doi', 0)} | — |")
    lines.append(f"| 重复率 | {bm.get('duplicate_rate', 0):.0%} | {om.get('duplicate_rate', 0):.0%} | 同一篇论文不再出现多次 |")
    lines.append(f"| DOI 可追溯比例 | 0%（无来源字段） | {prov:.0%} | 每条记录可回溯到库/查询/原始响应 |")
    lines.append(f"| 缺口声明 | 无（缺失被静默吞掉） | {gaps.get('high', 0)} 高 / {gaps.get('medium', 0)} 中 / {gaps.get('low', 0)} 低 | 未覆盖的库与字段被明确列出 |")
    lines.append(f"| 单源记录标注 | 无 | {n_single} 条 | 只在 1 个库出现的记录单独提示 |")
    lines.append("")
    lines.append("## 字段填充率\n")
    lines.append("| 字段 | 基础 Agent | 本 Skill |")
    lines.append("|---|---|---|")
    for f in ("title", "authors", "year", "journal", "doi", "abstract"):
        lines.append(f"| {f} | {bm['field_fill'].get(f, 0):.0%} | {om['field_fill'].get(f, 0):.0%} |")
    lines.append("")
    lines.append("## 复算方式\n")
    lines.append("python3 scripts/fs_cli.py all --case /input/case.json --work /app/work --out /app/output")
    lines.append("python3 scripts/compare.py --work /app/work --out /app/output")
    lines.append("```")
    lines.append("")
    lines.append("> 基础 Agent 的形态按题意定义为「同一查询机械复制到各库 + 响应直接拼接」；")
    lines.append("> 它不产生去重、字段映射与缺口声明，因此相关列为 0/无。此对照不夸大任何未测量的指标。")

    md = "\n".join(lines)
    with open(os.path.join(a.out, "compare.md"), "w", encoding="utf-8") as f:
        f.write(md)
    print(md)


if __name__ == "__main__":
    main()
