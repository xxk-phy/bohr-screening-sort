"""跨库字段归一 —— 把不同数据库的原始响应压到同一份 canonical 记录。

设计要点
1. 每个字段都带三种状态：present / absent / unknown。
   - absent  = 该库这条记录根本没有这个字段（覆盖缺口，可归因到库能力）
   - unknown = 字段存在但值为空、非法或无法解析（数据质量问题，不可当作"没有"）
   两者混淆是静默吞掉缺口的主要来源，因此这里强制区分。
2. 每个字段保留 raw_path（原始响应里的位置）与 raw_value，支持逐字段回溯。
3. 不做任何"猜测式补全"：缺 DOI 就是缺 DOI，不从标题推断。

只依赖标准库。
"""
from __future__ import annotations

import hashlib
import re
import unicodedata

SCHEMA_VERSION = "1.0"

PRESENT = "present"
ABSENT = "absent"
UNKNOWN = "unknown"

# ---------------------------------------------------------------- 基础清洗


def _s(v):
    if v is None:
        return ""
    if isinstance(v, (list, tuple)):
        v = v[0] if v else ""
    if isinstance(v, dict):
        for k in ("value", "name", "text", "title"):
            if k in v:
                return _s(v[k])
        return ""
    return str(v)


def clean_text(v):
    t = unicodedata.normalize("NFKC", _s(v))
    t = t.replace("\u00a0", " ").replace("\u200b", "")
    t = re.sub(r"<[^>]+>", " ", t)          # 去掉 JATS/HTML 标签
    t = re.sub(r"\s+", " ", t).strip()
    return t


def clean_doi(v):
    """保留原始大小写（给显示/回链用）；比对请用 doi_key()。"""
    t = clean_text(v)
    t = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:\s*)", "", t, flags=re.I)
    t = t.strip().rstrip(".")
    return t


def doi_key(v):
    return clean_doi(v).lower()


def clean_pmid(v):
    t = clean_text(v)
    m = re.search(r"(\d{4,9})", t)
    return m.group(1) if m else ""


def clean_arxiv(v):
    t = clean_text(v).lower()
    t = re.sub(r"^(arxiv:\s*|https?://arxiv\.org/abs/)", "", t)
    return t.strip()


def parse_year(v):
    """返回 (year:int|None, status)。无法解析时 status=unknown，缺字段时由调用方给 absent。"""
    t = clean_text(v)
    if not t:
        return None, UNKNOWN
    m = re.search(r"(1[6-9]\d{2}|20\d{2}|2100)", t)
    if not m:
        return None, UNKNOWN
    y = int(m.group(1))
    if 1500 <= y <= 2100:
        return y, PRESENT
    return None, UNKNOWN


def split_authors(raw):
    """把各种作者表示拆成 [{family, given, raw}]，保持原始顺序。

    需要处理三种真实形状：
      · Crossref/DataCite 结构化列表 [{family, given}]
      · Europe PMC 的 authorString："Zhang W, Li Q."
      · 只有整串姓名的 "Wei Zhang" / "Zhang, Wei"
    "Zhang W, Li Q." 这类"姓+缩写"串必须先按逗号切人，否则会把两个人并成一个。
    """
    out = []
    if not raw:
        return out
    items = raw if isinstance(raw, list) else [raw]
    for it in items:
        if isinstance(it, dict):
            fam = clean_text(it.get("family") or it.get("last") or it.get("surname") or "")
            giv = clean_text(it.get("given") or it.get("first") or it.get("forename") or "")
            lit = clean_text(it.get("literal") or it.get("name") or "")
            if lit and not fam:
                out.append({"family": "", "given": "", "raw": lit,
                            "normalized": _author_key(lit)})
            elif fam or giv:
                out.append({"family": fam, "given": giv,
                            "raw": (fam + ", " + giv).strip(", "),
                            "normalized": _author_key(fam + " " + giv)})
            continue

        t = clean_text(it)
        if not t:
            continue
        # 1) 分号 / and 明确分隔
        segs = [x.strip() for x in re.split(r"\s*;\s*|\s+and\s+", t) if x.strip()]
        if len(segs) > 1:
            for s in segs:
                out.append(_parse_one_author(s))
            continue
        # 2) "Zhang W, Li Q." —— 多人以逗号分隔，每段都是"姓 + 缩写"
        comma = [x.strip() for x in t.split(",") if x.strip()]
        ini = re.compile(r"^[^\W\d_][\w'\-\.]*\s+([A-Z]{1,3}\.?)$")
        if len(comma) >= 2 and all(ini.match(x) for x in comma):
            for s in comma:
                out.append(_parse_one_author(s))
            continue
        # 3) "Zhang, Wei"（姓, 名）
        if len(comma) == 2:
            out.append({"family": comma[0], "given": comma[1],
                        "raw": t, "normalized": _author_key(comma[0] + " " + comma[1])})
            continue
        # 4) 整串姓名
        out.append(_parse_one_author(t))
    return out


def _parse_one_author(t):
    parts = t.split()
    if not parts:
        return {"family": "", "given": "", "raw": t, "normalized": ""}
    # "Zhang W." / "Zhang W" —— 末段是缩写，首段是姓
    if len(parts) >= 2 and re.match(r"^[A-Z]{1,3}\.?$", parts[-1]):
        fam = parts[0]
        giv = " ".join(parts[1:])
    else:
        fam = parts[-1]
        giv = " ".join(parts[:-1])
    return {"family": clean_text(fam), "given": clean_text(giv),
            "raw": t, "normalized": _author_key(fam + " " + giv)}


def _author_key(name):
    t = unicodedata.normalize("NFKD", clean_text(name))
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = t.lower()
    t = re.sub(r"[^a-z\u4e00-\u9fff ]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


# ---------------------------------------------------------------- 字段映射
# 每个库 → canonical 字段 → 原始路径列表（按优先级尝试）
FIELD_MAP = {
    "crossref": {
        "title": ["title.0", "title"],
        "authors": ["author"],
        "year": ["published-print.date-parts.0.0", "published-online.date-parts.0.0",
                 "issued.date-parts.0.0", "created.date-parts.0.0"],
        "journal": ["container-title.0", "container-title"],
        "volume": ["volume"],
        "issue": ["issue"],
        "pages": ["page"],
        "doi": ["DOI"],
        "type": ["type"],
        "abstract": ["abstract"],
        "url": ["URL", "resource.primary.URL"],
        "publisher": ["publisher"],
        "issn": ["ISSN.0", "ISSN"],
        "language": ["language"],
    },
    "europepmc": {
        "title": ["title", "resultList.result.0.title"],
        "authors": ["authorString", "authorList.author"],
        "year": ["pubYear", "journalInfo.yearOfPublication"],
        "journal": ["journalTitle", "journalInfo.journal.title"],
        "volume": ["journalVolume", "journalInfo.volume"],
        "issue": ["issue", "journalInfo.issue"],
        "pages": ["pageInfo"],
        "doi": ["doi"],
        "pmid": ["pmid"],
        "pmcid": ["pmcid"],
        "type": ["pubType"],
        "abstract": ["abstractText"],
        "url": ["fullTextUrlList.fullTextUrl.0.url"],
        "language": ["language", "journalInfo.language"],
    },
    "openalex": {
        "title": ["title", "display_name"],
        "authors": ["authorships"],
        "year": ["publication_year"],
        "journal": ["primary_location.source.display_name", "host_venue.display_name"],
        "volume": ["biblio.volume"],
        "issue": ["biblio.issue"],
        "pages": ["biblio.first_page"],
        "doi": ["doi"],
        "type": ["type"],
        "abstract": ["abstract_inverted_index"],
        "url": ["primary_location.landing_page_url", "id"],
        "publisher": ["primary_location.source.host_organization_name"],
        "language": ["language"],
    },
    "pubmed": {
        "title": ["MedlineCitation.Article.ArticleTitle", "title"],
        "authors": ["MedlineCitation.Article.AuthorList.Author", "authors"],
        "year": ["MedlineCitation.Article.Journal.JournalIssue.PubDate.Year",
                 "MedlineCitation.DateCompleted.Year"],
        "journal": ["MedlineCitation.Article.Journal.Title"],
        "volume": ["MedlineCitation.Article.Journal.JournalIssue.Volume"],
        "issue": ["MedlineCitation.Article.Journal.JournalIssue.Issue"],
        "pages": ["MedlineCitation.Article.Pagination.MedlinePagination.MedlinePagination.MedlinePagination.MedlinePagination.StartPage",
                  "MedlineCitation.Article.Pagination.StartPage"],
        "doi": ["MedlineCitation.Article.ELocationID", "doi"],
        "pmid": ["MedlineCitation.PMID"],
        "abstract": ["MedlineCitation.Article.Abstract.AbstractText"],
        "type": ["MedlineCitation.Article.PublicationTypeList.PublicationType"],
    },
    "arxiv": {
        "title": ["title"],
        "authors": ["authors", "author"],
        "year": ["published", "updated"],
        "doi": ["doi"],
        "arxiv_id": ["id", "arxiv_id"],
        "abstract": ["summary", "abstract"],
        "type": ["categories.0", "primary_category"],
        "url": ["id", "link"],
    },
    "datacite": {
        "title": ["titles.0.title", "title"],
        "authors": ["creators"],
        "year": ["publicationYear", "year"],
        "doi": ["doi", "id"],
        "type": ["types.resourceTypeGeneral", "type"],
        "publisher": ["publisher"],
        "url": ["url"],
    },
    "generic": {
        "title": ["title", "Title", "display_name", "name", "article_title"],
        "authors": ["author", "authors", "AuthorList", "creators", "byline"],
        "year": ["year", "Year", "pubYear", "publication_year", "issued", "date", "published"],
        "journal": ["journal", "Journal", "journalTitle", "container-title", "venue", "source"],
        "volume": ["volume", "Volume"],
        "issue": ["issue", "Issue"],
        "pages": ["page", "pages", "pageInfo", "PageInfo"],
        "doi": ["doi", "DOI"],
        "pmid": ["pmid", "PMID"],
        "pmcid": ["pmcid", "PMCID"],
        "type": ["type", "pubType", "publication_type", "genre"],
        "abstract": ["abstract", "abstractText", "summary", "Abstract"],
        "url": ["url", "URL", "link", "href"],
        "publisher": ["publisher", "Publisher"],
        "language": ["language", "Language", "lang"],
    },
    "semantic_scholar": {
        "title": ["title"],
        "authors": ["authors"],
        "year": ["year"],
        "journal": ["venue", "journal.name"],
        "doi": ["externalIds.DOI", "doi"],
        "pmid": ["externalIds.PubMed"],
        "arxiv_id": ["externalIds.ArXiv"],
        "abstract": ["abstract"],
        "type": ["publicationTypes.0", "type"],
        "url": ["url"],
    },
}

IDENTIFIER_FIELDS = ("doi", "pmid", "pmcid", "arxiv_id", "openalex_id", "s2_id")
CORE_FIELDS = ("title", "authors", "year", "journal", "doi", "type")
ALL_FIELDS = ("title", "authors", "year", "journal", "volume", "issue", "pages",
              "doi", "pmid", "pmcid", "arxiv_id", "openalex_id", "s2_id",
              "type", "abstract", "url", "publisher", "language")


def dig(obj, path):
    """按 'a.b.0.c' 取值，取不到返回 (False, None)。"""
    cur = obj
    for part in path.split("."):
        if cur is None:
            return False, None
        if isinstance(cur, list):
            if not part.isdigit():
                return False, None
            i = int(part)
            if i >= len(cur):
                return False, None
            cur = cur[i]
        elif isinstance(cur, dict):
            if part not in cur:
                return False, None
            cur = cur[part]
        else:
            return False, None
    return True, cur


def _first(raw, paths):
    for p in paths:
        ok, v = dig(raw, p)
        if ok and v not in (None, "", [], {}):
            return p, v
    return None, None


def _field(value, status, source, raw_path=None, raw_value=None, note=None):
    d = {"value": value, "status": status, "source": source if status == PRESENT else None,
         "raw_path": raw_path}
    if raw_value is not None and isinstance(raw_value, (str, int, float)):
        txt = str(raw_value)
        d["raw_excerpt"] = txt[:240]
    if note:
        d["note"] = note
    return d


def to_canonical(raw, source, qid=None, record_index=None):
    """单条原始记录 → canonical record。"""
    source = (source or "").lower()
    mapping = FIELD_MAP.get(source) or FIELD_MAP["generic"]
    fields = {}
    for field in ALL_FIELDS:
        paths = mapping.get(field)
        if not paths:
            fields[field] = _field(None, ABSENT, source,
                                   note="该库不提供此字段（库能力缺口）")
            continue
        path, val = _first(raw, paths)
        if path is None:
            fields[field] = _field(None, ABSENT, source,
                                   note="该库提供此字段但本条记录未返回（记录级缺口）")
            continue
        # 逐字段类型化
        if field in ("title", "journal", "type", "publisher", "language", "url", "pages",
                     "volume", "issue"):
            t = clean_text(val)
            if not t:
                fields[field] = _field(None, UNKNOWN, source, path, val)
            elif field == "doi":
                fields[field] = _field(clean_doi(val), PRESENT, source, path, val)
            else:
                fields[field] = _field(t, PRESENT, source, path, val)
        elif field in ("doi",):
            t = clean_doi(val)
            fields[field] = _field(t or None, PRESENT if t else UNKNOWN, source, path, val)
        elif field in ("pmid", "pmcid"):
            t = clean_pmid(val) if field == "pmid" else clean_text(val).upper()
            fields[field] = _field(t or None, PRESENT if t else UNKNOWN, source, path, val)
        elif field == "arxiv_id":
            t = clean_arxiv(val)
            fields[field] = _field(t or None, PRESENT if t else UNKNOWN, source, path, val)
        elif field == "year":
            y, st = parse_year(val)
            fields[field] = _field(y, st, source, path, val)
        elif field == "authors":
            au = split_authors(val if not isinstance(val, dict) else [val])
            if source == "openalex" and isinstance(val, list):
                au = []
                for a in val:
                    nm = clean_text((a or {}).get("author", {}).get("display_name", ""))
                    if nm:
                        au.append({"family": nm.split()[-1] if nm.split() else "",
                                   "given": " ".join(nm.split()[:-1]),
                                   "raw": nm, "normalized": _author_key(nm)})
            fields[field] = _field(au, PRESENT if au else UNKNOWN, source, path, None)
        elif field == "abstract":
            if source == "openalex" and isinstance(val, dict):
                # 倒排索引还原
                pos = []
                for word, idxs in val.items():
                    for i in idxs:
                        pos.append((i, word))
                t = clean_text(" ".join(w for _, w in sorted(pos)))
            else:
                t = clean_text(val)
            fields[field] = _field(t or None, PRESENT if t else UNKNOWN, source, path, None)
        elif field in ("openalex_id", "s2_id"):
            t = clean_text(val)
            fields[field] = _field(t or None, PRESENT if t else UNKNOWN, source, path, val)
        else:
            fields[field] = _field(clean_text(val), PRESENT, source, path, val)

    rec = {
        "schema_version": SCHEMA_VERSION,
        "source": source,
        "query_id": qid,
        "source_record_index": record_index,
        "fields": fields,
        "raw_ref": f"raw/{qid or 'unknown'}.json#{record_index}",
    }
    rec["record_id"] = _local_id(source, fields, record_index)
    return rec


def _local_id(source, fields, idx):
    """单库记录的稳定 ID；只依赖内容，不依赖顺序。"""
    for k in ("doi", "pmid", "arxiv_id", "openalex_id", "s2_id"):
        v = fields.get(k, {}).get("value")
        if v:
            return f"{source}:{k}:{(str(v).lower() if k == 'doi' else v)}"
    t = (fields.get("title", {}).get("value") or "")[:120]
    y = fields.get("year", {}).get("value") or ""
    h = hashlib.sha1(f"{t}|{y}".encode("utf-8")).hexdigest()[:10]
    return f"{source}:t:{h}"


# ---------------------------------------------------------------- 抽取入口


def extract_records(payload, source):
    """从任意常见响应形状里找出记录列表。"""
    if payload is None:
        return []
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        return []
    cands = [
        ("resultList.result", None), ("message.items", None), ("results", None),
        ("data", None), ("records", None), ("hits", None), ("items", None),
        ("esearchresult.idlist", "idlist"), ("response.docs", None),
        ("data.records", None), ("payload", None),
    ]
    for path, _flag in cands:
        ok, v = dig(payload, path)
        if ok and isinstance(v, list) and v:
            return v
    for k in ("results", "data", "records", "items", "hits", "docs"):
        v = payload.get(k)
        if isinstance(v, list):
            return v
        if isinstance(v, dict):
            inner = extract_records(v, source)
            if inner:
                return inner
    # 兜底：形状未知时，递归收集所有"看起来像一条文献记录"的 dict
    loose = []

    def scan(node, depth=0):
        if depth > 5:
            return
        if isinstance(node, dict):
            keys = {str(k).lower() for k in node.keys()}
            if keys & {"title", "doi", "pmid", "pmcid", "arxiv_id"}:
                loose.append(node)
                return
            for v in node.values():
                scan(v, depth + 1)
        elif isinstance(node, list):
            for v in node:
                scan(v, depth + 1)

    scan(payload)
    return loose


def normalize_payload(payload, source, qid=None):
    raws = extract_records(payload, source)
    out = []
    for i, raw in enumerate(raws):
        if isinstance(raw, str):
            raw = {"title": raw}
        if not isinstance(raw, dict):
            continue
        out.append(to_canonical(raw, source, qid=qid, record_index=i))
    return out