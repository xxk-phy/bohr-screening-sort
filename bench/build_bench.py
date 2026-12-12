"""抓真实多库响应（OpenAlex + Europe PMC + arXiv）做成可复跑的小型 benchmark。

三库都有真实的重复论文（同一篇在 OpenAlex 有 DOI、在 Europe PMC 有 PMID、在 arXiv 有预印本），
正好用来验证去重与字段合并；抓取时间与 endpoint 写进每个 case.json 的 provenance，便于复核。
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
CASES = os.path.join(HERE, "cases")

QUERIES = [
    ("01-qfi-flow", "quantum fisher information flow open quantum systems"),
    ("02-metrology-nonmarkov", "non-markovian quantum metrology Fisher information"),
    ("03-perovskite", "perovskite solar cell stability degradation"),
    ("04-qfi-broad", "quantum fisher information"),
    ("05-known-paper", "\"Robust quantum metrological schemes based on protection of quantum Fisher information\""),
]
SELECT = ("id,doi,title,display_name,authorships,publication_year,primary_location,"
          "biblio,type,abstract_inverted_index,language")
UA = {"User-Agent": "bohr-federated-search-bench/1.0 (local validation)"}


def get(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.status, r.read()


def fetch_openalex(q):
    url = "https://api.openalex.org/works?" + urllib.parse.urlencode(
        {"search": q, "per-page": 20, "select": SELECT, "mailto": "bench@example.org"})
    return url, json.loads(get(url)[1].decode("utf-8"))


def fetch_epmc(q):
    url = "https://www.ebi.ac.uk/europepmc/webservices/rest/search?" + urllib.parse.urlencode(
        {"query": q, "format": "json", "pageSize": 20, "resultType": "core"})
    return url, json.loads(get(url)[1].decode("utf-8"))


def fetch_arxiv(q):
    # 不加引号：arXiv 把空格当 AND，加引号会要求整串连续匹配，容易 0 命中
    url = "http://export.arxiv.org/api/query?" + urllib.parse.urlencode(
        {"search_query": f"all:{q}", "start": 0, "max_results": 5})
    return url, get(url)[1].decode("utf-8", "replace")


def main():
    os.makedirs(CASES, exist_ok=True)
    ok = 0
    for name, q in QUERIES:
        d = os.path.join(CASES, name)
        os.makedirs(d, exist_ok=True)
        prov, got = {}, 0
        for src, fn in (("openalex", "openalex.json"), ("europepmc", "europepmc.json")):
            try:
                url, payload = (fetch_openalex if src == "openalex" else fetch_epmc)(q)
                with open(os.path.join(d, fn), "w", encoding="utf-8") as f:
                    json.dump(payload, f, ensure_ascii=False)
                prov[src] = {"endpoint": url, "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                                                          time.gmtime())}
                got += 1
            except Exception as e:  # noqa: BLE001
                print(f"[skip] {name}/{src}: {type(e).__name__}: {e}")
        try:
            url, xml = fetch_arxiv(q)
            with open(os.path.join(d, "arxiv.xml"), "w", encoding="utf-8") as f:
                f.write(xml)
            prov["arxiv"] = {"endpoint": url, "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                                                          time.gmtime())}
            got += 1
        except Exception as e:  # noqa: BLE001
            print(f"[skip] {name}/arxiv: {type(e).__name__}: {e}")

        srcs = [s for s in ("openalex", "europepmc", "arxiv") if s in prov]
        resp = {s: ("openalex.json" if s == "openalex" else
                    "europepmc.json" if s == "europepmc" else "arxiv.xml") for s in srcs}
        case = {"case_id": name, "research_question": q, "sources": srcs,
                "source_responses": resp, "output_contract": {},
                "provenance": {"note": "真实响应快照，用于本地同条件对照，不是赛事正式案例",
                               "sources": prov}}
        with open(os.path.join(d, "case.json"), "w", encoding="utf-8") as f:
            json.dump(case, f, ensure_ascii=False, indent=2)
        print(f"[ok] {name}: {len(srcs)} sources -> {srcs}")
        ok += 1
    print(f"built {ok}/{len(QUERIES)} cases in {CASES}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())