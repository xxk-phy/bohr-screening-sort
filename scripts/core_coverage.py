"""覆盖率与缺口统计 —— 让"哪些库/字段没覆盖到"变成结构化结论，而不是沉默。

输出三块：
  source_matrix  每个库的尝试次数、状态、返回条数、错误类别、覆盖判定
  field_matrix   每个关键字段的 present/unknown/absent 分布与覆盖率
  gaps           缺口清单，逐条带类型、严重度、证据与建议动作
另含单库独有记录（只在 1 个库出现的"盲区提示"）与参考集比对（若案例提供）。
"""
from __future__ import annotations

from core_normalize import ABSENT, PRESENT, UNKNOWN

KEY_FIELDS = ["title", "authors", "year", "journal", "doi", "type", "abstract"]

ERROR_CLASS = {
    "timeout": "超时",
    "rate_limited": "限流",
    "auth": "鉴权/权限",
    "http_4xx": "请求非法",
    "http_5xx": "服务端错误",
    "parse_error": "响应格式异常",
    "encoding_error": "编码异常",
    "network": "网络不可达",
    "not_attempted": "未尝试",
    "ok": "正常",
}


def source_matrix(source_status, normalized):
    """source_status: [{source, query_id, status, http_status, error_class, n_records, note}]"""
    counts = {}
    for r in normalized:
        counts[r["source"]] = counts.get(r["source"], 0) + 1
    by_src = {}
    for s in source_status:
        key = s.get("source")
        by_src.setdefault(key, []).append(s)

    rows = []
    for src in sorted(set(list(by_src.keys()) + list(counts.keys()))):
        runs = by_src.get(src, [])
        ok = [r for r in runs if r.get("status") == "ok"]
        bad = [r for r in runs if r.get("status") != "ok" and r.get("status") != "skipped"]
        classes = sorted({r.get("error_class") or r.get("status") for r in bad})
        n = counts.get(src, 0)
        if n > 0 and not bad:
            cov = "full"
        elif n > 0 and bad:
            cov = "partial"
        elif n == 0 and bad:
            cov = "failed"
        else:
            cov = "not_attempted"
        rows.append({
            "source": src,
            "attempts": len(runs),
            "queries": sorted({r.get("query_id") for r in runs if r.get("query_id")}),
            "status": "ok" if not bad else "degraded",
            "coverage": cov,
            "records_returned": n,
            "error_classes": classes,
            "error_labels": [ERROR_CLASS.get(c, c) for c in classes],
            "notes": sorted({r.get("note") for r in runs if r.get("note")}),
        })
    return rows


def field_matrix(merged):
    rows = {}
    n = len(merged) or 1
    for f in KEY_FIELDS:
        p = sum(1 for m in merged if (m["fields"].get(f) or {}).get("status") == PRESENT)
        u = sum(1 for m in merged if (m["fields"].get(f) or {}).get("status") == UNKNOWN)
        a = sum(1 for m in merged if (m["fields"].get(f) or {}).get("status") == ABSENT)
        rows[f] = {"present": p, "unknown": u, "absent": a,
                   "total": len(merged),
                   "coverage_rate": round(p / n, 4),
                   "sources_supporting": sorted({m["fields"][f].get("source")
                                                 for m in merged
                                                 if (m["fields"].get(f) or {}).get("source")})}
    return rows


def build_gaps(src_rows, fld_rows, merged, extra_gaps=None):
    gaps = []
    for s in src_rows:
        if s["coverage"] in ("failed", "not_attempted"):
            gaps.append({
                "gap_id": f"G-SRC-{s['source']}",
                "type": "source_unavailable",
                "severity": "high",
                "source": s["source"],
                "evidence": {"attempts": s["attempts"], "error_classes": s["error_classes"]},
                "statement": f"{s['source']} 本轮未取得可用结果（{('、'.join(s['error_labels']) or '未尝试')}），该库覆盖为缺口，结论不得当作已覆盖。",
                "action": "换用备用字段/镜像接口重试；仍失败则在结论中列为未覆盖库",
            })
        elif s["coverage"] == "partial":
            gaps.append({
                "gap_id": f"G-PART-{s['source']}",
                "type": "source_partial",
                "severity": "medium",
                "source": s["source"],
                "evidence": {"attempts": s["attempts"], "error_classes": s["error_classes"],
                             "records_returned": s["records_returned"]},
                "statement": f"{s['source']} 部分查询失败，返回 {s['records_returned']} 条，覆盖不完整。",
                "action": "在下游结论中标注部分覆盖；对失败查询做一次降级重试",
            })
    IDENTITY_CRITICAL = ("doi", "title", "year", "authors")

    for f, r in fld_rows.items():
        if not r["total"] or f == "abstract":
            continue
        rate = r["coverage_rate"]
        if f in IDENTITY_CRITICAL:
            if rate >= 0.5:
                continue
            sev = "high"
        else:
            # 非身份字段（type/volume/issue/pages 等）缺失常见，样本小的时候不报
            if rate >= 0.6 or r["total"] < 3 or rate >= 0.3:
                continue
            sev = "medium"
        gaps.append({
            "gap_id": f"G-FLD-{f}",
            "type": "field_low_coverage",
            "severity": sev,
            "field": f,
            "evidence": {"present": r["present"], "unknown": r["unknown"],
                         "absent": r["absent"], "total": r["total"]},
            "statement": f"字段 {f} 覆盖率 {rate:.0%}，其中 {r['absent']} 条为来源未提供、{r['unknown']} 条为有空值/非法值。",
            "action": "按字段映射表换用其他来源补齐；仍缺的逐条标注为缺失，不得猜测填充",
        })
    single = [{"merged_id": m["merged_id"], "title": m["fields"]["title"].get("value"),
               "source": m["sources"][0] if m["sources"] else None}
              for m in merged if m.get("single_source_only")]
    if single:
        gaps.append({
            "gap_id": "G-SINGLE",
            "type": "single_source_records",
            "severity": "low",
            "evidence": {"count": len(single), "items": single[:50]},
            "statement": f"{len(single)} 条记录只在一个库出现，未获第二来源交叉验证：可能是该库独有收录，也可能是其他库漏检。",
            "action": "对这类记录单独复核题名/DOI，或在结论中标注为单源证据",
        })
    retracted = []
    for m in merged:
        t = str((m["fields"].get("type") or {}).get("value") or "").lower()
        a = str((m["fields"].get("abstract") or {}).get("value") or "").lower()[:400]
        if "retract" in t or "retract" in a or "撤稿" in t or "撤稿" in a:
            retracted.append({"merged_id": m["merged_id"],
                              "title": (m["fields"].get("title") or {}).get("value")})
    if retracted:
        gaps.append({
            "gap_id": "G-RETRACT",
            "type": "retracted_work",
            "severity": "high",
            "evidence": {"count": len(retracted), "items": retracted[:50]},
            "statement": f"{len(retracted)} 条记录被识别为撤稿声明或含撤稿标记，引用前必须剔除或标注。",
            "action": "在候选集中标记 excluded_retracted，不纳入后续分析",
        })
    conflicts = [c for m in merged for c in m.get("conflicts", [])]
    if conflicts:
        gaps.append({
            "gap_id": "G-CONFLICT",
            "type": "field_conflict",
            "severity": "low",
            "evidence": {"count": len(conflicts), "sample": conflicts[:10]},
            "statement": f"存在 {len(conflicts)} 处跨库字段冲突，已按优先级规则消解并保留候选值。",
            "action": "人工抽查高影响字段（年份、作者数、期刊）",
        })
    if extra_gaps:
        gaps.extend(extra_gaps)
    gaps.sort(key=lambda g: ({"high": 0, "medium": 1, "low": 2}.get(g["severity"], 3), g["gap_id"]))
    return gaps


def compare_reference(merged, reference_ids, reference_records=None):
    """若案例给了参考集（期望命中的文献列表），算命中率并对漏检归因。"""
    if not reference_ids:
        return {"available": False,
                "note": "案例未提供参考集，覆盖率只能按来源/字段矩阵报告，不做召回率声明"}
    ref_ids = [str(x).lower() for x in reference_ids]
    have_doi = {}
    have_title = {}
    for m in merged:
        d = (m["fields"].get("doi") or {}).get("value")
        t = (m["fields"].get("title") or {}).get("value") or ""
        if d:
            have_doi[str(d).lower()] = m["merged_id"]
        if t:
            have_title[t[:120].lower()] = m["merged_id"]
    hit, miss = [], []
    for rid in ref_ids:
        if rid in have_doi:
            hit.append({"ref": rid, "merged_id": have_doi[rid]})
        elif rid in have_title:
            hit.append({"ref": rid, "merged_id": have_title[rid]})
        else:
            miss.append({
                "ref": rid,
                "omission_type": "not_retrieved",
                "attribution": "未在任何已查询来源的返回中出现",
                "next_action": "改用题名/作者检索，或标注为未覆盖",
            })
    n = len(ref_ids) or 1
    return {"available": True, "n_reference": len(ref_ids), "n_hit": len(hit),
            "recall": round(len(hit) / n, 4), "hits": hit, "misses": miss,
            "note": "命中按 DOI 优先、题名次之匹配；未命中一律记为未取回，不补造"}


def coverage_report(source_status, normalized, merged, reference_ids=None, extra_gaps=None):
    src = source_matrix(source_status, normalized)
    fld = field_matrix(merged)
    gaps = build_gaps(src, fld, merged, extra_gaps)
    ref = compare_reference(merged, reference_ids)
    n = len(merged) or 1
    with_prov = sum(1 for m in merged if m.get("provenance", {}).get("chain"))
    return {
        "sources": src,
        "field_matrix": fld,
        "gaps": gaps,
        "gap_counts": {
            "high": sum(1 for g in gaps if g["severity"] == "high"),
            "medium": sum(1 for g in gaps if g["severity"] == "medium"),
            "low": sum(1 for g in gaps if g["severity"] == "low"),
        },
        "records": {
            "n_merged": len(merged),
            "n_single_source": sum(1 for m in merged if m.get("single_source_only")),
            "n_multi_source": sum(1 for m in merged if not m.get("single_source_only")),
            "provenance_completeness": round(with_prov / n, 4),
            "median_confidence": _median([m.get("confidence", 0) for m in merged]),
        },
        "reference_comparison": ref,
        "method_note": "absent（来源不提供该字段）与 unknown（有字段无值）分开统计；覆盖率不估算不可见库的内容。",
    }


def _median(xs):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return 0.0
    mid = len(xs) // 2
    return round(xs[mid] if len(xs) % 2 else (xs[mid - 1] + xs[mid]) / 2, 3)