"""按案例的 output_contract 生成 result.json，并输出可逐条核对的证据链。

契约自适应，是这个 Skill 能在未知案例上跑通的关键：
  1. 若 case 给了 output_contract / contract / output_schema，优先按它填字段；
  2. 没给就用默认契约（results[] + 关键字段 + 每条的来源与状态）；
  3. 契约里出现但本 Skill 无法从数据得到的字段，一律填 null 并在 contract_notes 里写明
     "该字段无数据来源"，绝不臆造内容。
"""
from __future__ import annotations

import json
import os
import re

DEFAULT_CONTAINER = "results"
DEFAULT_FIELDS = ["title", "authors", "year", "journal", "doi", "type",
                  "source_records", "status", "evidence_ref"]
CONTAINER_NAMES = ("results", "candidates", "records", "papers", "items",
                   "findings", "literature", "hits", "retrieved", "documents")

FIELD_ALIASES = {
    "title": ["title", "题名", "标题", "name", "paper_title"],
    "authors": ["authors", "作者", "author", "creator"],
    "year": ["year", "年份", "publication_year", "pub_year", "date"],
    "journal": ["journal", "期刊", "venue", "container_title", "source_title"],
    "doi": ["doi", "DOI"],
    "pmid": ["pmid", "PMID"],
    "abstract": ["abstract", "摘要", "summary"],
    "type": ["type", "类型", "publication_type", "genre"],
    "url": ["url", "link", "链接"],
}


def _get_contract(case):
    for k in ("output_contract", "contract", "output_schema", "output", "expected_output"):
        v = case.get(k) if isinstance(case, dict) else None
        if v:
            return k, v
    return None, None


def detect_contract(case):
    """→ {container, fields, top_keys, source_key, note}"""
    key, raw = _get_contract(case)
    info = {"contract_key": key, "container": DEFAULT_CONTAINER,
            "fields": list(DEFAULT_FIELDS), "top_keys": [], "note": "", "raw": raw}
    if raw is None:
        info["note"] = "案例未声明 output_contract，使用默认契约（results[] + 关键字段 + 来源/状态）"
        return info

    text = json.dumps(raw, ensure_ascii=False)
    # 容器名
    for c in CONTAINER_NAMES:
        if re.search(rf'"{c}"', text):
            info["container"] = c
            break
    # 字段名
    found = []
    if isinstance(raw, dict):
        cand = []
        for v in raw.values():
            if isinstance(v, list):
                cand += [x for x in v if isinstance(x, str)]
            elif isinstance(v, dict):
                cand += [k for k in v.keys()]
        if isinstance(raw.get("fields"), list):
            cand += [x for x in raw["fields"] if isinstance(x, str)]
        cand += list(raw.keys())
    elif isinstance(raw, list):
        cand = [x for x in raw if isinstance(x, str)]
    else:
        cand = []
    low = [str(x).strip() for x in cand]
    for canon, aliases in FIELD_ALIASES.items():
        if any(a.lower() in [x.lower() for x in low] or a in text for a in aliases):
            found.append(canon)
    if found:
        info["fields"] = sorted(set(found) | {"status", "evidence_ref"})
    # 顶层必需键
    if isinstance(raw, dict):
        info["top_keys"] = [k for k in raw.keys() if k not in CONTAINER_NAMES]
    info["note"] = f"按案例 output_contract（{key}）自适应填充；未识别字段保留 default+extra"
    return info


def _author_str(authors):
    out = []
    for a in authors or []:
        fam = a.get("family") or ""
        giv = a.get("given") or ""
        out.append(f"{fam}, {giv}".strip(", ") if fam else a.get("raw", ""))
    return out


def _record_status(merged):
    """complete = 识别实体所需的核心字段齐全；其余为 partial（缺什么写在 _missing_fields）。"""
    f = merged["fields"]
    core_ok = bool(f.get("title", {}).get("value")) and bool(f.get("year", {}).get("value")) \
        and bool(merged.get("identity_basis"))
    secondary = [n for n in ("journal", "authors") if not f.get(n, {}).get("value")]
    if core_ok and not secondary:
        return "complete"
    return "partial"


def record_view(merged, container_fields):
    f = merged["fields"]
    view = {}
    for k in container_fields:
        if k in ("source_records", "sources", "provenance"):
            view[k] = [{"source": c["source"], "record_id": c["record_id"],
                        "query_id": c["query_id"], "raw_ref": c["raw_ref"]}
                       for c in merged["provenance"]["chain"]]
        elif k == "status":
            view[k] = _record_status(merged)
        elif k == "evidence_ref":
            view[k] = merged["merged_id"]
        elif k == "authors":
            view[k] = _author_str(f.get("authors", {}).get("value"))
        elif k == "merged_id":
            view[k] = merged["merged_id"]
        elif k == "confidence":
            view[k] = merged["confidence"]
        elif k == "field_sources":
            view[k] = {name: meta.get("source") for name, meta in f.items() if meta.get("source")}
        elif k in f:
            view[k] = f[k].get("value")
        else:
            view[k] = None
    view["_field_status"] = {k: f[k].get("status") for k in f}
    view["_missing_fields"] = [m["field"] for m in merged["missing_fields"]]
    view["_conflicts"] = len(merged.get("conflicts", []))
    return view


def build_result(case, profile, merged, coverage, plan=None, run_meta=None, screening=None):
    cid = (case or {}).get("case_id") or (case or {}).get("id") or (profile or {}).get("case_id") or "unknown-case"
    c = detect_contract(case or {})
    records = [record_view(m, c["fields"]) for m in merged]
    if screening:
        by_id = {r["merged_id"]: r for r in screening["ranking"]}
        for rec, m in zip(records, merged):
            s = by_id.get(m["merged_id"]) or {}
            rec["rank"] = s.get("rank")
            rec["relevance_score"] = s.get("score")
            rec["screening_decision"] = s.get("decision")
            rec["screening_reason"] = s.get("reason")
            rec["matched_query_terms"] = s.get("matched_terms")
            rec["evidence_tier"] = s.get("tier")
            rec["confidence_label"] = s.get("confidence")
        # 交付顺序按相关性，而不是按内部 ID：调用方拿到就能用
        records.sort(key=lambda r: (r.get("rank") is None, r.get("rank") or 10 ** 6))

    result = {
        "case_id": cid,
        "status": "complete" if coverage["gap_counts"]["high"] == 0 else "partial",
        "schema_version": "1.0",
        "generated_by": "bohr-screening-sort/1.0",
        "contract": {"source_key": c["contract_key"], "container": c["container"],
                     "fields": c["fields"], "note": c["note"]},
        "summary": {
            "n_records": len(merged),
            "n_single_source": coverage["records"]["n_single_source"],
            "n_multi_source": coverage["records"]["n_multi_source"],
            "n_sources_expected": len(coverage["sources"]),
            "n_sources_ok": sum(1 for s in coverage["sources"] if s["coverage"] == "full"),
            "n_sources_partial": sum(1 for s in coverage["sources"] if s["coverage"] == "partial"),
            "n_sources_failed": sum(1 for s in coverage["sources"] if s["coverage"] in ("failed", "not_attempted")),
            "provenance_completeness": coverage["records"]["provenance_completeness"],
            "n_conflicts_resolved": sum(len(m.get("conflicts", [])) for m in merged),
            "n_gaps_high": coverage["gap_counts"]["high"],
            "n_gaps_medium": coverage["gap_counts"]["medium"],
        },
        "sources": [{"source": s["source"], "coverage": s["coverage"],
                     "records_returned": s["records_returned"],
                     "error_classes": s["error_classes"]} for s in coverage["sources"]],
        "field_coverage": coverage["field_matrix"],
        "gaps": coverage["gaps"],
        "reference_comparison": coverage["reference_comparison"],
        "review_window": ({
            "k": int(((case or {}).get("top_k") or 20)),
            "merged_ids": [r["merged_id"] for r in screening["ranking"][: int(((case or {}).get("top_k") or 20))]],
            "note": "前 k 条是用户真正会看的位置；k 可由 case.json 的 top_k 覆盖",
        } if screening else None),
        "screening": ({"n_records": screening["n_records"], "counts": screening["counts"],
                       "policy": screening["policy"], "query_terms": screening["terms"][:15]}
                      if screening else None),
        "artifacts": {
            "evidence": "evidence.json",
            "arbitration": "arbitration.csv",
            "coverage": "coverage.json",
            "screening": "screening.csv",
            "comparison": "comparison.md",
            "merged": "merged.json",
            "plan": "plan.json" if plan else None,
        },
        "contract_notes": [c["note"]] if c["note"] else [],
    }
    if c["top_keys"]:
        for k in c["top_keys"]:
            if k not in result:
                result[k] = None
                result["contract_notes"].append(f"契约字段 {k} 无对应数据来源，置 null（未臆造）")
    if c.get("raw") is not None:
        # 契约回显：把案例原始契约原样带上，并逐键标注 filled / null_no_source，
        # 让复核者一眼看出"哪些字段是按契约填的、哪些是没有数据来源"
        result["contract_echo"] = {
            "contract_key": c["contract_key"],
            "container": c["container"],
            "raw": c["raw"],
            "mapping": {k: ("filled" if (k in result and result[k] is not None) else "null_no_source")
                        for k in (c["top_keys"] or [])},
        }
    result[c["container"]] = records
    if run_meta:
        result["run_meta"] = run_meta
    return result


def write_outputs(out_dir, result, merged, clusters, arbitration, coverage, logs, screening=None):
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    ev = []
    for m in merged:
        ev.append({
            "merged_id": m["merged_id"],
            "identity_basis": m["identity_basis"],
            "n_sources": m["n_sources"],
            "chain": m["provenance"]["chain"],
            "field_sources": {k: v.get("source") for k, v in m["fields"].items() if v.get("source")},
            "raw_paths": {k: v.get("raw_path") for k, v in m["fields"].items() if v.get("raw_path")},
            "conflicts": m.get("conflicts", []),
            "missing_fields": [x["field"] for x in m["missing_fields"]],
            "unknown_fields": [x["field"] for x in m["unknown_fields"]],
            "confidence": m["confidence"],
        })
    # 用 .json（数组）而不是 .jsonl：平台只收 json/csv/md/txt，单行 JSONL 会被预检拒收
    with open(os.path.join(out_dir, "evidence.json"), "w", encoding="utf-8") as f:
        json.dump(ev, f, ensure_ascii=False, indent=2)

    with open(os.path.join(out_dir, "arbitration.csv"), "w", encoding="utf-8") as f:
        f.write("left_record,right_record,title_similarity,author_overlap,year_delta,reason,left_title,right_title,left_doi,right_doi\n")
        for a in arbitration:
            row = [a["left"], a["right"], str(a.get("title_similarity")), str(a.get("author_overlap")),
                   str(a.get("year_delta")), a.get("reason", ""),
                   (a.get("left_title") or "").replace(",", " "),
                   (a.get("right_title") or "").replace(",", " "),
                   a.get("left_doi") or "", a.get("right_doi") or ""]
            f.write(",".join(row) + "\n")

    with open(os.path.join(out_dir, "coverage.json"), "w", encoding="utf-8") as f:
        json.dump(coverage, f, ensure_ascii=False, indent=2)
    with open(os.path.join(out_dir, "merged.json"), "w", encoding="utf-8") as f:
        json.dump(merged, f, ensure_ascii=False, indent=2)
    with open(os.path.join(out_dir, "clusters.json"), "w", encoding="utf-8") as f:
        json.dump(clusters, f, ensure_ascii=False, indent=2)
    with open(os.path.join(out_dir, "run_log.json"), "w", encoding="utf-8") as f:
        json.dump(logs, f, ensure_ascii=False, indent=2)
    if screening:
        import core_screen
        core_screen.write_csv(os.path.join(out_dir, "screening.csv"), screening)
    return sorted(os.listdir(out_dir))