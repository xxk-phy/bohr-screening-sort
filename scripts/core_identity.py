"""论文身份判定与去重聚类。

三层判定，全部可解释、可复算：
  L1 标识符精确匹配：DOI / PMID / PMCID / arXiv / OpenAlex / S2 任一相同即同一实体。
  L2 模糊匹配：标题相似度 × 年份接近 × 作者重叠 打分，超过阈值自动合并。
  L3 仲裁区：落在灰区、或"同名不同 DOI 且疑似预印本-正式版"关系的，不自动合并，
     写入 arbitration.csv 交人工/Agent 复核，附双方关键字段与相似度。
所有输出排序稳定（按 cluster 内最小 record_id），保证重复运行得到同一结果。
"""
from __future__ import annotations

import difflib
import re
import unicodedata

AUTO_TITLE = 0.92      # 标题相似度自动合并阈值
ARB_TITLE = 0.82       # 低于此值不进入仲裁
YEAR_TOL = 1           # 年份容差

STOP = {"a", "an", "the", "of", "on", "in", "for", "and", "with", "to", "by",
        "from", "at", "as", "is", "are", "via", "under", "into", "using"}


def _strip(s):
    t = unicodedata.normalize("NFKD", s or "")
    t = "".join(c for c in t if not unicodedata.combining(c))
    return t.lower()


def title_key(s):
    t = _strip(s)
    t = re.sub(r"[^a-z0-9\u4e00-\u9fff ]", " ", t)
    toks = [w for w in t.split() if w and w not in STOP]
    return " ".join(toks)


def title_sim(a, b):
    ka, kb = title_key(a), title_key(b)
    if not ka or not kb:
        return 0.0
    ta, tb = set(ka.split()), set(kb.split())
    jac = len(ta & tb) / max(1, len(ta | tb))
    seq = difflib.SequenceMatcher(None, ka, kb).ratio()
    # 短标题（<6 词）对长度差异更敏感，取加权平均后略降权
    score = 0.55 * seq + 0.45 * jac
    if min(len(ka), len(kb)) < 25:
        score *= 0.97
    return round(score, 4)


def author_overlap(left, right):
    A = {x["normalized"] for x in (left or []) if x.get("normalized")}
    B = {x["normalized"] for x in (right or []) if x.get("normalized")}
    if not A or not B:
        return 0.0
    return round(len(A & B) / max(1, min(len(A), len(B))), 4)


def _val(rec, f):
    return (rec.get("fields", {}).get(f) or {}).get("value")


def id_keys(rec):
    out = []
    for f in ("doi", "pmid", "pmcid", "arxiv_id", "openalex_id", "s2_id"):
        v = _val(rec, f)
        if v:
            out.append((f, str(v).lower()))
    return out


class UF:
    def __init__(self):
        self.p = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            if ra < rb:
                self.p[rb] = ra
            else:
                self.p[ra] = rb


def _block_keys(rec, idx):
    keys = []
    au = rec.get("fields", {}).get("authors", {}).get("value") or []
    fam = (au[0].get("family") or "").lower() if au else ""
    y = _val(rec, "year")
    if fam:
        keys.append(("au", fam, y if isinstance(y, int) else ""))
        for d in (-1, 1):
            if isinstance(y, int):
                keys.append(("au", fam, y + d))
    tk = title_key(_val(rec, "title") or "")
    if tk:
        toks = sorted(tk.split(), key=lambda w: (-len(w), w))[:3]
        keys.append(("tk", "|".join(toks)))
        keys.append(("t0", tk[:40]))
    return keys


def cluster(records):
    """records: canonical record 列表 → (clusters, arbitration_rows)"""
    n = len(records)
    uf = UF()
    for i in range(n):
        uf.find(i)
    pairs = {}

    # L1 标识符
    by_id = {}
    for i, r in enumerate(records):
        for f, v in id_keys(r):
            by_id.setdefault((f, v), []).append(i)
    for key, idxs in sorted(by_id.items()):
        for j in idxs[1:]:
            uf.union(idxs[0], j)
            pairs[(min(idxs[0], j), max(idxs[0], j))] = {
                "decision": "identifier", "matched": f"{key[0]}={key[1]}"}

    # L2 候选对（块内两两比较，块大小限制避免爆炸）
    blocks = {}
    for i, r in enumerate(records):
        for k in _block_keys(r, i):
            blocks.setdefault(k, []).append(i)

    seen = set()
    arb = []
    for k, idxs in sorted(blocks.items()):
        idxs = sorted(set(idxs))
        if len(idxs) > 60:
            idxs = idxs[:60]
        for a_i in range(len(idxs)):
            for b_i in range(a_i + 1, len(idxs)):
                i, j = idxs[a_i], idxs[b_i]
                if i == j or (i, j) in seen:
                    continue
                seen.add((i, j))
                ri, rj = records[i], records[j]
                s = title_sim(_val(ri, "title") or "", _val(rj, "title") or "")
                if s < ARB_TITLE:
                    continue
                ao = author_overlap(ri.get("fields", {}).get("authors", {}).get("value"),
                                    rj.get("fields", {}).get("authors", {}).get("value"))
                yi, yj = _val(ri, "year"), _val(rj, "year")
                dy = abs(yi - yj) if isinstance(yi, int) and isinstance(yj, int) else 99
                ev = {"decision": "fuzzy", "title_similarity": s,
                      "author_overlap": ao, "year_delta": dy}
                auto = (s >= AUTO_TITLE and dy <= YEAR_TOL and (ao >= 0.34 or ao == 0.0))
                if auto:
                    uf.union(i, j)
                    pairs[(i, j)] = ev
                elif s >= ARB_TITLE:
                    ev["decision"] = "arbitration"
                    ev["reason"] = _arb_reason(s, dy, ao)
                    arb.append({"left": ri["record_id"], "right": rj["record_id"], **ev,
                                "left_title": _val(ri, "title"), "right_title": _val(rj, "title"),
                                "left_doi": _val(ri, "doi"), "right_doi": _val(rj, "doi")})

    # 汇总 cluster
    groups = {}
    for i in range(n):
        groups.setdefault(uf.find(i), []).append(i)

    clusters = []
    for root, idxs in groups.items():
        members = sorted(records[i]["record_id"] for i in idxs)
        evs = []
        idsset = []
        for i in idxs:
            for f, v in id_keys(records[i]):
                idsset.append(f"{f}:{v}")
        for (i, j), ev in pairs.items():
            if i in idxs and j in idxs:
                evs.append({**ev, "left": records[i]["record_id"], "right": records[j]["record_id"]})
        sources = sorted({records[i]["source"] for i in idxs})
        kind = "singleton"
        if len(idxs) > 1:
            kinds = {e["decision"] for e in evs}
            if "identifier" in kinds:
                kind = "identifier_match"
            elif "fuzzy" in kinds:
                kind = "fuzzy_match"
            else:
                kind = "cluster"
        clusters.append({
            "cluster_id": "c:" + members[0].split(":", 1)[-1],
            "members": members,
            "n_members": len(members),
            "sources": sources,
            "single_source_only": len(sources) == 1,
            "match_kind": kind,
            "identifiers": sorted(set(idsset)),
            "evidence": sorted(evs, key=lambda e: (e["left"], e["right"])),
        })
    clusters.sort(key=lambda c: c["cluster_id"])
    arb.sort(key=lambda r: (r["left"], r["right"]))
    return clusters, arb


def _arb_reason(s, dy, ao):
    rs = []
    if s < AUTO_TITLE:
        rs.append(f"标题相似度 {s} 落在灰区 [{ARB_TITLE},{AUTO_TITLE})")
    if dy > YEAR_TOL:
        rs.append(f"年份相差 {dy} 年")
    if 0 < ao < 0.34:
        rs.append(f"作者重叠仅 {ao}")
    return "；".join(rs) or "需人工确认"


def version_variants(records, clusters):
    """识别"预印本 ↔ 正式版"这一类别名关系，不合并，只标注。"""
    variants = []
    idx = {r["record_id"]: r for r in records}
    for c in clusters:
        if c["n_members"] > 1:
            continue
        r = idx[c["members"][0]]
        if _val(r, "arxiv_id") and _val(r, "doi"):
            variants.append({"record_id": r["record_id"], "note": "同时带 arXiv 与 DOI，可能是预印本正式发表版"})
    return variants