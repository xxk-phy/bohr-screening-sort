"""多库查询适配层：按各库语法编排查询，处理分页/限流/超时，并把失败分类。

原则
  · 优先使用案例自带的原始响应（离线可复现）；没有才发真实请求。
  · 任何来源失败都返回结构化 error_class，绝不静默返回空列表冒充"没有结果"。
  · 每个请求都留 request 元数据（url/params/耗时/尝试次数），供溯源链使用。
  · 只做只读检索，不绕过任何访问控制；无 API Key 的库按匿名额度使用。
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

UA = "bohr-federated-search/1.0 (academic meta-search skill; contact: local run)"
DEFAULT_TIMEOUT = 6
MAX_RETRY = 1
SLEEP_BETWEEN = 0.2

SOURCES = ["crossref", "europepmc", "openalex", "pubmed", "arxiv", "datacite", "semantic_scholar"]

SOURCE_LABEL = {
    "crossref": "Crossref",
    "europepmc": "Europe PMC",
    "openalex": "OpenAlex",
    "pubmed": "PubMed",
    "arxiv": "arXiv",
    "datacite": "DataCite",
    "semantic_scholar": "Semantic Scholar",
}

SOURCE_STRENGTH = {
    "crossref": "DOI/期刊/卷期页/出版年 权威，覆盖全学科期刊与会议录；摘要常缺",
    "europepmc": "生命科学全文与摘要，带 PMID/PMCID 与引用关系；非生医覆盖弱",
    "openalex": "跨学科大覆盖，作者机构消歧与引用计数好；元数据精度略低于 Crossref",
    "pubmed": "生医权威，MeSH 与 PMID；不含非生医",
    "arxiv": "预印本，版本与发布时间；无正式卷期页",
    "datacite": "数据集/软件/预注册等非论文 DOI；无期刊卷期",
    "semantic_scholar": "摘要与引用图，跨学科；限流严格，字段可能缺",
}


def _classify(exc=None, code=None, body=""):
    if code is not None:
        if code == 429:
            return "rate_limited"
        if code in (401, 403):
            return "auth"
        if 400 <= code < 500:
            return "http_4xx"
        if 500 <= code < 600:
            return "http_5xx"
        return "ok"
    if isinstance(exc, urllib.error.URLError) or isinstance(exc, TimeoutError):
        return "network"
    if isinstance(exc, json.JSONDecodeError):
        return "parse_error"
    if isinstance(exc, UnicodeDecodeError):
        return "encoding_error"
    return "network"


def http_get(url, params=None, timeout=DEFAULT_TIMEOUT, headers=None, want="json"):
    if params:
        url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            elapsed = round(time.time() - t0, 3)
            if want == "xml":
                return {"ok": True, "payload": raw, "url": url, "elapsed": elapsed,
                        "http_status": resp.status, "error_class": "ok"}
            try:
                text = raw.decode("utf-8", errors="replace")
                return {"ok": True, "payload": json.loads(text), "url": url,
                        "elapsed": elapsed, "http_status": resp.status, "error_class": "ok"}
            except json.JSONDecodeError as e:
                return {"ok": False, "payload": None, "url": url, "elapsed": elapsed,
                        "http_status": getattr(resp, "status", None), "error_class": _classify(e)}
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8", "replace")[:400]
        except Exception:
            pass
        return {"ok": False, "payload": None, "url": url,
                "elapsed": round(time.time() - t0, 3), "http_status": e.code,
                "error_class": _classify(code=e.code), "note": body}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "payload": None, "url": url,
                "elapsed": round(time.time() - t0, 3), "http_status": None,
                "error_class": _classify(e), "note": str(e)[:200]}


# ------------------------------------------------------------ 查询编排

def build_query(source, question, terms=None, limit=10, filters=None):
    """按各库语法把科研问题改写成该库可执行的查询，返回 (endpoint, params, want, qid_suffix)"""
    q = (question or "").strip()
    if terms:
        q = " ".join(terms) if isinstance(terms, list) else str(terms)
    filters = filters or {}
    if source == "crossref":
        params = {"query.bibliographic": q, "rows": limit,
                  "select": "DOI,title,author,issued,published-print,published-online,"
                            "container-title,volume,issue,page,type,abstract,URL,ISSN,language,publisher"}
        if filters.get("from_year"):
            params["filter"] = f"from-pub-date:{filters['from_year']}-01-01"
        return "https://api.crossref.org/works", params, "json", "bibliographic"
    if source == "europepmc":
        params = {"query": q, "format": "json", "pageSize": limit, "resultType": "core"}
        return "https://www.ebi.ac.uk/europepmc/webservices/rest/search", params, "json", "query"
    if source == "openalex":
        params = {"search": q, "per-page": limit,
                  "select": "id,doi,title,display_name,authorships,publication_year,"
                            "primary_location,biblio,type,abstract_inverted_index,language"}
        return "https://api.openalex.org/works", params, "json", "search"
    if source == "pubmed":
        params = {"db": "pubmed", "term": q, "retmax": limit, "retmode": "json"}
        return "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi", params, "json", "esearch"
    if source == "arxiv":
        params = {"search_query": f'all:"{q}"', "start": 0, "max_results": limit}
        return "http://export.arxiv.org/api/query", params, "xml", "query"
    if source == "datacite":
        params = {"query": q, "page[size]": limit}
        return "https://api.datacite.org/dois", params, "json", "query"
    if source == "semantic_scholar":
        params = {"query": q, "limit": limit,
                  "fields": "title,authors,year,venue,externalIds,abstract,publicationTypes,url"}
        return "https://api.semanticscholar.org/graph/v1/paper/search", params, "json", "search"
    raise ValueError(f"unknown source: {source}")


def _parse_arxiv_xml(raw_bytes):
    ns = {"a": "http://www.w3.org/2005/Atom"}
    root = ET.fromstring(raw_bytes)
    out = []
    for e in root.findall("a:entry", ns):
        out.append({
            "id": (e.findtext("a:id", default="", namespaces=ns) or "").strip(),
            "title": (e.findtext("a:title", default="", namespaces=ns) or "").strip(),
            "authors": [{"name": (a.findtext("a:name", default="", namespaces=ns) or "").strip()}
                        for a in e.findall("a:author", ns)],
            "published": (e.findtext("a:published", default="", namespaces=ns) or "").strip(),
            "summary": (e.findtext("a:summary", default="", namespaces=ns) or "").strip(),
            "categories": [(c.get("term") or "") for c in e.findall("a:category", ns)],
            "doi": "",
        })
    return {"feed": {"entry": out}}


def search(source, question, limit=10, offline_payload=None, filters=None,
           terms=None, timeout=DEFAULT_TIMEOUT):
    """执行一次检索，返回统一结构（含请求元数据与错误分类）。"""
    qid = f"{source}-q1"
    if offline_payload is not None:
        try:
            endpoint, params, want, mode = build_query(source, question, terms=terms,
                                                       limit=limit, filters=filters)
        except ValueError:
            endpoint, params, want, mode = None, {}, "json", "generic"
        return {
            "source": source, "query_id": qid, "status": "ok",
            "payload": offline_payload, "query": question,
            "request": {"mode": "case_fixture", "endpoint": endpoint,
                        "params": params, "note": "使用案例提供的原始响应，未发网络请求"},
            "http_status": None, "error_class": "ok", "attempts": 0,
        }
    endpoint, params, want, mode = build_query(source, question, terms=terms,
                                               limit=limit, filters=filters)
    last = None
    for attempt in range(MAX_RETRY + 1):
        r = http_get(endpoint, params, timeout=timeout, want=want)
        r["attempts"] = attempt + 1
        if r["ok"]:
            payload = r["payload"]
            if want == "xml":
                try:
                    payload = _parse_arxiv_xml(payload)
                except Exception as e:  # noqa: BLE001
                    r.update(ok=False, payload=None, error_class=_classify(e))
                    last = r
                    continue
            return {"source": source, "query_id": qid, "status": "ok", "payload": payload,
                    "query": question,
                    "request": {"mode": "live", "endpoint": endpoint, "params": params},
                    "http_status": r["http_status"], "error_class": "ok",
                    "elapsed": r["elapsed"], "attempts": r["attempts"]}
        last = r
        if r["error_class"] in ("rate_limited", "http_5xx", "network"):
            time.sleep(1.0 * (attempt + 1))
            continue
        break
        # 不可重试的错误（auth/http_4xx/parse）直接降级
    return {"source": source, "query_id": qid, "status": "failed", "payload": None,
            "query": question,
            "request": {"mode": "live", "endpoint": endpoint, "params": params},
            "http_status": last.get("http_status") if last else None,
            "error_class": last.get("error_class") if last else "network",
            "note": (last or {}).get("note", ""), "attempts": (last or {}).get("attempts", 1)}


# ------------------------------------------------------------ 案例夹具

FIXTURE_HINT_KEYS = (
    "source_responses", "responses", "raw_responses", "fixtures", "search_results",
    "results_by_source", "sources", "hits", "records", "retrieval",
)


def _resolve_path(p, base_dir=None):
    """把案例里写的响应路径解析成真实存在的文件；找不到返回 None。"""
    if not isinstance(p, str) or not p.strip():
        return None
    cands = [os.path.expanduser(p)]
    if not os.path.isabs(p):
        if base_dir:
            cands.append(os.path.join(base_dir, p))
        cands.append(os.path.join(os.getcwd(), p))
        cands.append(os.path.join("/input", p))
    for c in cands:
        if os.path.isfile(c):
            return c
    return None


def _load_response_file(path):
    """读一个响应文件：JSON 优先，其次 Atom/XML，最后按纯文本兜底。"""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except Exception:  # noqa: BLE001
        return None
    s = raw.decode("utf-8", "replace").strip()
    if not s:
        return None
    if path.lower().endswith(".json") or s[:1] in "[{":
        try:
            return json.loads(s)
        except Exception:  # noqa: BLE001
            pass
    if path.lower().endswith(".xml") or s[:1] == "<":
        try:
            return _parse_arxiv_xml(raw)
        except Exception:  # noqa: BLE001
            return {"_raw_text": s}
    return {"_raw_text": s}


def find_fixtures(case, base_dir=None):
    """在 case.json 里找出各库的原始响应。返回 {source: payload}。

    响应可以是内联 JSON，也可以是一个文件路径字符串（案例常见做法：
    "source_responses": {"crossref": "/input/crossref.json"}）。
    """
    found = {}

    def walk(node, depth=0):
        if depth > 4 or not isinstance(node, (dict, list)):
            return
        if isinstance(node, dict):
            for k, v in node.items():
                lk = str(k).lower()
                if lk in SOURCES:
                    if isinstance(v, (dict, list)):
                        found.setdefault(lk, v)
                    elif isinstance(v, str):
                        fp = _resolve_path(v, base_dir)
                        if fp:
                            loaded = _load_response_file(fp)
                            if loaded is not None:
                                found.setdefault(lk, loaded)
                            else:
                                found.setdefault(lk, {"_path": fp, "_raw_text": ""})
                elif lk in FIXTURE_HINT_KEYS:
                    walk(v, depth + 1)
                elif isinstance(v, (dict, list)) and depth < 3:
                    walk(v, depth + 1)
        else:
            for v in node:
                walk(v, depth + 1)

    walk(case)
    if not found:
        loose = _loose_records(case)
        if loose:
            found["case_input"] = loose
    return found


def _loose_records(case):
    """形状未知时，递归捞出"像一条文献记录"的 dict，作为单一来源 case_input。"""
    out = []

    def scan(node, depth=0):
        if depth > 5:
            return
        if isinstance(node, dict):
            keys = {str(k).lower() for k in node.keys()}
            if keys & {"title", "doi", "pmid", "pmcid", "arxiv_id"}:
                out.append(node)
                return
            for v in node.values():
                scan(v, depth + 1)
        elif isinstance(node, list):
            for v in node:
                scan(v, depth + 1)

    scan(case)
    return out