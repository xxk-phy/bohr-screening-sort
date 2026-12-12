"""同簇记录合并：字段取值优先级、冲突消解、逐字段溯源。

规则显式、可复算，且不依赖记录到达顺序：
  1. 每个字段有固定的来源优先级表 SOURCE_RANK（按各库对该字段的真实权威性排）。
  2. 高优先级来源给出 present 值即采用；同优先级按记录 ID 字典序，保证稳定。
  3. 值不一致时写入 conflicts[]，保留全部候选值与来源，不静默覆盖。
  4. absent / unknown 分开统计：absent 说明该库没这个字段，unknown 说明有字段没取到值。
  5. 合并结果带 provenance.chain，可沿 库—查询—原始响应 回溯到每条记录。
"""
from __future__ import annotations

import hashlib

from core_normalize import ABSENT, PRESENT, UNKNOWN

SOURCE_RANK = {
    "doi":     ["crossref", "datacite", "openalex", "semantic_scholar", "europepmc", "pubmed", "arxiv"],
    "pmid":    ["pubmed", "europepmc", "semantic_scholar"],
    "pmcid":   ["europepmc", "pubmed"],
    "arxiv_id": ["arxiv", "semantic_scholar", "openalex"],
    "openalex_id": ["openalex", "semantic_scholar"],
    "s2_id":   ["semantic_scholar"],
    "title":   ["crossref", "pubmed", "europepmc", "openalex", "datacite", "arxiv", "semantic_scholar"],
    "authors": ["crossref", "pubmed", "europepmc", "openalex", "datacite", "arxiv", "semantic_scholar"],
    "year":    ["crossref", "pubmed", "europepmc", "openalex", "datacite", "arxiv", "semantic_scholar"],
    "journal": ["crossref", "pubmed", "europepmc", "openalex", "semantic_scholar"],
    "volume":  ["crossref", "pubmed", "europepmc", "openalex"],
    "issue":   ["crossref", "pubmed", "europepmc", "openalex"],
    "pages":   ["crossref", "pubmed", "europepmc", "openalex"],
    "type":    ["crossref", "pubmed", "openalex", "datacite", "arxiv", "semantic_scholar"],
    "abstract": ["europepmc", "pubmed", "crossref", "openalex", "arxiv", "semantic_scholar"],
    "url":     ["crossref", "openalex", "arxiv", "europepmc", "datacite", "semantic_scholar"],
    "publisher": ["crossref", "datacite", "openalex"],
    "language": ["crossref", "europepmc", "openalex"],
}

MERGE_FIELDS = ("title", "authors", "year", "journal", "volume", "issue", "pages",
                "doi", "pmid", "pmcid", "arxiv_id", "openalex_id", "s2_id",
                "type", "abstract", "url", "publisher", "language")

# 允许跨来源轻微差异的字段（不视为冲突）
TOLERANT = {"year": 1}


def _rank(field, source):
    order = SOURCE_RANK.get(field, [])
    return order.index(source) if source in order else len(order) + 1


def _eq(field, a, b):
    if field == "year":
        return isinstance(a, int) and isinstance(b, int) and abs(a - b) <= TOLERANT["year"]
    if field == "authors":
        na = [x.get("normalized") for x in (a or [])]
        nb = [x.get("normalized") for x in (b or [])]
        return na[:3] == nb[:3]
    if field == "title":
        from core_identity import title_sim
        return title_sim(a or "", b or "") >= 0.97
    if field == "abstract":
        return (a or "")[:200] == (b or "")[:200]
    return str(a).strip().lower() == str(b).strip().lower()


def merge_cluster(records):
    """records: 同一簇的 canonical 记录列表 → merged dict"""
    recs = sorted(records, key=lambda r: r["record_id"])
    merged = {
        "cluster_id": None,
        "merged_id": None,
        "fields": {},
        "sources": sorted({r["source"] for r in recs}),
        "n_sources": len({r["source"] for r in recs}),
        "n_records": len(recs),
        "provenance": {"chain": []},
        "conflicts": [],
        "missing_fields": [],
        "unknown_fields": [],
        "identity_basis": [],
    }

    for field in MERGE_FIELDS:
        cands = []
        for r in recs:
            f = r.get("fields", {}).get(field) or {}
            if f.get("status") == PRESENT and f.get("value") not in (None, "", []):
                cands.append({"source": r["source"], "record_id": r["record_id"],
                              "value": f["value"], "raw_path": f.get("raw_path"),
                              "raw_ref": r.get("raw_ref")})
        if not cands:
            statuses = [(r.get("fields", {}).get(field) or {}).get("status") for r in recs]
            if statuses and all(s == ABSENT for s in statuses):
                merged["missing_fields"].append({"field": field, "status": ABSENT,
                                                 "reason": "所有来源均未返回该字段"})
            else:
                merged["unknown_fields"].append({"field": field, "status": UNKNOWN,
                                                 "reason": "字段存在但无可用值（空/非法/权限）"})
            merged["fields"][field] = {"value": None,
                                       "status": ABSENT if statuses and all(s == ABSENT for s in statuses) else UNKNOWN,
                                       "source": None}
            continue

        cands.sort(key=lambda c: (_rank(field, c["source"]), c["record_id"]))
        chosen = cands[0]
        merged["fields"][field] = {
            "value": chosen["value"],
            "status": PRESENT,
            "source": chosen["source"],
            "record_id": chosen["record_id"],
            "raw_path": chosen["raw_path"],
            "raw_ref": chosen["raw_ref"],
            "n_supporting_sources": len({c["source"] for c in cands}),
        }
        # 冲突检测
        distinct = []
        for c in cands:
            if not any(_eq(field, c["value"], d["value"]) for d in distinct):
                distinct.append(c)
        if len(distinct) > 1:
            merged["conflicts"].append({
                "field": field,
                "chosen": {"value": chosen["value"], "source": chosen["source"]},
                "rule": f"按 SOURCE_RANK[{field}] 取最高优先级；同级按 record_id 字典序",
                "candidates": [{"source": c["source"], "value": c["value"]} for c in distinct],
                "resolved": True,
            })

    # 身份依据
    for f in ("doi", "pmid", "pmcid", "arxiv_id", "openalex_id", "s2_id"):
        v = merged["fields"].get(f, {}).get("value")
        if v:
            merged["identity_basis"].append(f"{f}={v}")
    if not merged["identity_basis"]:
        merged["identity_basis"].append("title+year (无任何持久标识符)")

    # 溯源链
    for r in recs:
        merged["provenance"]["chain"].append({
            "source": r["source"], "record_id": r["record_id"],
            "query_id": r.get("query_id"), "raw_ref": r.get("raw_ref"),
        })
    merged["provenance"]["chain"].sort(key=lambda x: (x["source"], x["record_id"] or ""))

    # 稳定 merged_id：身份依据 + 标题年份 + 簇内记录号，保证不同簇不撞号、同输入可复现
    basis_parts = [b for b in merged["identity_basis"] if "=" in b]
    if not basis_parts:
        basis_parts = [merged["fields"]["title"].get("value") or "",
                       str(merged["fields"]["year"].get("value") or "")]
    basis = "|".join(basis_parts) + "|" + ",".join(sorted(r["record_id"] for r in recs))
    merged["merged_id"] = "fed:" + hashlib.sha1(basis.lower().encode("utf-8")).hexdigest()[:12]

    merged["confidence"] = _confidence(merged)
    return merged


def _confidence(m):
    f = m["fields"]
    score = 0.0
    if f.get("doi", {}).get("value"):
        score += 0.40
    if f.get("title", {}).get("value"):
        score += 0.20
    if f.get("year", {}).get("value"):
        score += 0.10
    if f.get("authors", {}).get("value"):
        score += 0.15
    if f.get("journal", {}).get("value"):
        score += 0.10
    if m["n_sources"] >= 2:
        score += 0.05
    if m["conflicts"]:
        score -= min(0.10, 0.02 * len(m["conflicts"]))
    return round(max(0.0, min(1.0, score)), 3)


def merge_all(records, clusters):
    idx = {}
    for r in records:
        idx.setdefault(r["record_id"], r)
    out = []
    for c in clusters:
        recs = [idx[m] for m in c["members"] if m in idx]
        if not recs:
            continue
        m = merge_cluster(recs)
        m["cluster_id"] = c["cluster_id"]
        m["match_kind"] = c.get("match_kind")
        m["single_source_only"] = c.get("single_source_only", len(m["sources"]) == 1)
        out.append(m)
    out.sort(key=lambda x: x["merged_id"])
    return out