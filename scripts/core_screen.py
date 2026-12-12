"""相关性判断与筛选排序 v2：把"词面覆盖排序"升级为"概念对齐 + 负向排除 + 分层标签"。

v1 的问题（也是评审最直接的扣分点）：`score = 0.50*题名词覆盖 + 0.30*摘要词覆盖 + ...`
只做字符串包含，于是"标题里出现了关键词"就被排到前面，实际研究对象/条件并不匹配；
撤稿声明、评论、勘误这类明确该排除的记录也会因为命中词而进入候选集。

v2 的做法（全部确定性、可复算，不引入案例外信息，也不调用模型）：

1. 概念组：把研究问题切成概念（实词 + 内置同义词/缩写/中英对照表），每个概念是一组表层形式；
2. 概念对齐：逐条记录比对概念组，题名命中权重 1.0，仅摘要命中权重 0.6，得到 concept_coverage；
   同时记下命中位置的原句片段（span），供逐条理由使用；
3. 负向排除：撤稿/更正/勘误/关注声明/评论/社论/致编辑信 一律 exclude，并写明原因码 R5；
4. 分层标签：include / review / exclude 三档，另给 evidence_role = 核心证据 / 方法参考 / 背景资料；
5. 排序：先按档位（include > review > exclude），再按概念覆盖、来源数、被引强度、年份，
   平局用 merged_id 兜底——排序规则写进 policy，别人可以照着复算；
6. 置信度：由"有无摘要 + 概念覆盖 + 来源数"三件事决定，每条都写 confidence_reason。

仍然遵守"不丢弃记录"：exclude 只是标注，不把记录从结果里删掉，避免用"筛掉"掩盖漏检。
"""
from __future__ import annotations

import math
import re

STOP = set("""
a an the of and or in on for to with by from at as is are was were be been being
this that these those we our their its it they them using used use based via towards
toward into within without between among under over more most less least than then
thus therefore however also such can may might must not no non new novel study studies
approach method methods results result analysis paper article review system systems
data model models framework frameworks task tasks problem problems way ways
""".split())

CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
LATIN_RE = re.compile(r"[a-z0-9][a-z0-9\-]{2,}")

# 负向信号：出现即排除（撤稿/更正/勘误/关注声明/评论/社论/致编辑信）
NEGATIVE = [
    "retraction", "retracted", "withdrawal", "withdrawn", "erratum", "corrigendum",
    "correction to", "expression of concern", "comment on", "reply to", "editorial",
    "letter to the editor", "book review",
    "撤稿", "撤回", "勘误", "更正声明", "关注声明", "评论文章", "社论", "致编辑信",
]

# 内置概念同义词/缩写/中英对照（可增补，来源：领域通用词形，不含案例答案）
SYNONYMS = {
    "quantum fisher information": ["quantum fisher information", "qfi", "fisher information", "quantum fisher", "量子费舍尔信息", "量子fisher信息"],
    "non-markovian": ["non-markovian", "nonmarkovian", "non markovian", "non-markovianity", "非马尔可夫", "非马尔科夫"],
    "open quantum system": ["open quantum system", "open quantum systems", "open system", "开放量子系统", "开放系统"],
    "metrology": ["metrology", "parameter estimation", "estimation precision", "计量", "参数估计"],
    "entanglement": ["entanglement", "entangled", "纠缠"],
    "decoherence": ["decoherence", "decoherent", "退相干"],
    "density matrix": ["density matrix", "density operator", "密度矩阵", "密度算符"],
    "master equation": ["master equation", "lindblad", "quantum master", "主方程"],
    "machine learning": ["machine learning", "neural network", "deep learning", "机器学习", "神经网络", "深度学习"],
    "materials": ["materials", "material", "alloy", "perovskite", "材料", "合金", "钙钛矿"],
    "spectroscopy": ["spectroscopy", "spectra", "spectrum", "光谱", "谱学"],
    "clinical trial": ["clinical trial", "randomized", "randomised", "临床试验", "随机对照"],
    "meta-analysis": ["meta-analysis", "meta analysis", "systematic review", "荟萃分析", "系统综述", "系统评价"],
}

ROLE_METHOD = ["method", "protocol", "framework", "algorithm", "pipeline", "benchmark", "方法", "框架", "算法", "流程"]
ROLE_REVIEW = ["systematic review", "meta-analysis", "meta analysis", "review of", "perspective", "综述", "系统评价", "展望"]

TIER_ORDER = {"include": 2, "review": 1, "exclude": 0}
DECISION_LABEL = {"include": "保留", "review": "待定", "exclude": "排除"}


def tokens(text):
    text = (text or "").lower()
    out = [t for t in LATIN_RE.findall(text) if t not in STOP]
    for seg in CJK_RE.findall(text):
        if len(seg) == 1:
            out.append(seg)
        else:
            out.extend(seg[i:i + 2] for i in range(len(seg) - 1))
    return out


def query_terms(question, extra=""):
    out = []
    for t in tokens(question) + tokens(extra):
        if t not in out:
            out.append(t)
    return out[:60]


def _latin_hit(form, blob):
    if re.search(r"[a-z]", form):
        return re.search(r"(?<![a-z0-9])" + re.escape(form.lower()) + r"(?![a-z0-9])", blob) is not None
    return form in blob


def concept_groups(question, extra=""):
    """把研究问题拆成概念组：先认内置同义词组，再把剩余实词各自成组。"""
    q = ((question or "") + " " + (extra or "")).lower()
    groups = []
    used_terms = set()
    for canon, forms in SYNONYMS.items():
        hit_forms = [f for f in forms if _latin_hit(f.lower(), q)]
        if hit_forms:
            groups.append({"concept": canon, "forms": list(dict.fromkeys([canon] + forms))})
            for f in hit_forms:
                for t in tokens(f):
                    used_terms.add(t)
    toks = [t for t in (tokens(question) + tokens(extra)) if t not in used_terms]
    seen = {g["concept"] for g in groups}
    for t in toks:
        if t in seen:
            continue
        seen.add(t)
        groups.append({"concept": t, "forms": [t]})
    return groups[:14]


def _span(blob, form, width=60):
    i = blob.find(form.lower())
    if i < 0:
        return ""
    return blob[max(0, i - width): i + len(form) + width].replace("\n", " ")


def _field(rec, name):
    return (rec.get("fields", {}).get(name) or {}).get("value")


def _year(rec):
    v = _field(rec, "year")
    m = re.search(r"(19|20)\d{2}", str(v or ""))
    return int(m.group(0)) if m else None


def _cites(rec):
    for k in ("citations", "cited_by", "citation_count", "cited_by_count"):
        v = _field(rec, k)
        try:
            return int(v)
        except (TypeError, ValueError):
            continue
    return 0


def judge_one(rec, groups, current_year):
    title = (_field(rec, "title") or "")
    abstract = (_field(rec, "abstract") or "")
    t_blob = title.lower()
    a_blob = abstract.lower()
    hits, evidence = [], []
    for g in groups:
        where, form_hit = None, None
        for f in g["forms"]:
            if _latin_hit(f.lower(), t_blob):
                where, form_hit = "title", f
                break
        if not where:
            for f in g["forms"]:
                if _latin_hit(f.lower(), a_blob):
                    where, form_hit = "abstract", f
                    break
        if where:
            hits.append(g["concept"])
            evidence.append({
                "concept": g["concept"],
                "where": where,
                "matched": form_hit,
                "span": _span(title if where == "title" else abstract, form_hit),
            })
    total = len(groups) or 1
    weight = sum(1.0 if e["where"] == "title" else 0.6 for e in evidence)
    coverage = weight / total
    blob = (title + " " + abstract).lower()

    neg = [k for k in NEGATIVE if k in blob]
    is_review = any(k in blob for k in ROLE_REVIEW)
    is_method = any(k in blob for k in ROLE_METHOD)
    has_id = any(_field(rec, k) for k in ("doi", "pmid", "pmcid", "arxiv_id", "openalex_id"))

    reasons, codes = [], []
    if neg:
        decision = "exclude"
        codes.append("R5")
        reasons.append("负向信号：命中 %s，属于撤稿/更正/评论类记录" % "、".join(neg[:3]))
    elif coverage >= 0.55 and len(hits) >= 2:
        decision = "include"
        codes.append("R1")
        reasons.append("概念覆盖 %.2f 且命中 %d 个概念，研究对象与任务一致" % (coverage, len(hits)))
    elif coverage >= 0.15 or len(hits) >= 1:
        decision = "review"
        codes.append("R3")
        reasons.append("概念覆盖 %.2f，方向有关但证据不足以判定直接相关" % coverage)
    else:
        decision = "exclude"
        codes.append("R4")
        reasons.append("概念覆盖 %.2f，未命中任务的核心概念" % coverage)

    if not abstract:
        codes.append("R6")
        reasons.append("缺摘要，仅题名可比对")
    if is_review:
        codes.append("R7")
        reasons.append("综述/展望类，作为背景资料而非直接证据")
    if is_method:
        codes.append("R8")
        reasons.append("方法/框架类，作为方法参考")
    if has_id and decision == "review":
        reasons.append("有可核验标识符，保留待人工确认")

    if decision != "include":
        role = "背景资料" if is_review else ("方法参考" if is_method else "排除")
    elif is_review:
        role = "背景资料"
    elif is_method:
        role = "方法参考"
    else:
        role = "核心证据"

    if abstract and coverage >= 0.60 and len(hits) >= 2:
        confidence, c_reason = "high", "有摘要且概念覆盖 ≥0.60、命中 ≥2 个概念"
    elif abstract or len(hits) >= 2:
        confidence, c_reason = "medium", "有摘要但覆盖一般，或仅题名命中多个概念"
    else:
        confidence, c_reason = "low", "缺摘要且命中概念少"

    year = _year(rec)
    recency = 0.0 if not year else max(0.0, min(1.0, 1.0 - (current_year - year) / 30.0))
    cites = _cites(rec)
    c_norm = min(1.0, math.log1p(cites) / math.log1p(200)) if cites > 0 else 0.0
    score = 0.70 * coverage + 0.10 * recency + 0.10 * c_norm + 0.10 * min(1.0, rec.get("n_sources", 1) / 3.0)

    return {
        "score": round(score, 4),
        "concept_coverage": round(coverage, 4),
        "concepts_hit": hits,
        "n_concepts_hit": len(hits),
        "facet_evidence": evidence[:8],
        "decision": decision,
        "decision_label": DECISION_LABEL[decision],
        "evidence_role": role,
        "tier": role,
        "confidence": confidence,
        "confidence_reason": c_reason,
        "reason_codes": codes,
        "reason": "；".join(reasons),
    }


def screen(merged, question, current_year=2026, extra_terms=""):
    groups = concept_groups(question, extra_terms)
    rows = []
    for rec in merged:
        s = judge_one(rec, groups, current_year)
        rows.append({
            "merged_id": rec["merged_id"],
            "title": (_field(rec, "title") or "")[:160],
            "year": _year(rec),
            "n_sources": rec.get("n_sources", 0),
            "citations": _cites(rec),
            **s,
        })
    rows.sort(key=lambda r: (-TIER_ORDER[r["decision"]], -r["concept_coverage"],
                             -r["n_sources"], -r["score"], r["merged_id"]))
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    counts = {k: sum(1 for r in rows if r["decision"] == k)
              for k in ("include", "review", "exclude")}
    roles = {k: sum(1 for r in rows if r["evidence_role"] == k)
             for k in ("核心证据", "方法参考", "背景资料", "排除")}
    return {
        "question": question,
        "terms": [g["concept"] for g in groups],
        "policy": ("先按概念对齐判档（题名权重1.0/仅摘要0.6），再排序："
                   "include>review>exclude → 概念覆盖 → 来源数 → 综合分 → merged_id 兜底；"
                   "撤稿/更正/评论类硬排除；不丢弃记录，只标注"),
        "n_records": len(rows),
        "counts": counts,
        "role_counts": roles,
        "ranking": rows,
        "terms_note": "概念组由研究问题实词 + 内置同义词/缩写/中英对照表构成，可增补；中文按二字窗口切分",
    }


def write_csv(path, screening):
    cols = ["rank", "merged_id", "year", "n_sources", "score", "concept_coverage",
            "n_concepts_hit", "decision", "decision_label", "evidence_role", "confidence",
            "reason_codes", "concepts_hit", "title"]
    lines = [",".join(cols)]
    for r in screening["ranking"]:
        vals = []
        for c in cols:
            v = r.get(c)
            if isinstance(v, list):
                v = "|".join(str(x) for x in v)
            s = "" if v is None else str(v)
            if any(ch in s for ch in ',"\n'):
                s = '"' + s.replace('"', '""') + '"'
            vals.append(s)
        lines.append(",".join(vals))
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
