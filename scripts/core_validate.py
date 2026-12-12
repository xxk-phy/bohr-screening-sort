"""提交前自检：契约完整性、来源不造假、溯源完整性、计数一致性、可重复性。

任何一项不通过都给出可执行的修复建议，避免"看起来交了、其实不可核验"。
"""
from __future__ import annotations

import hashlib
import json
import os


def _load(p):
    with open(p, "r", encoding="utf-8") as f:
        return json.load(f)


def _collect_identifiers(case, work_dir):
    """收集案例原始响应里出现过的全部标识符，用于"不许凭空造 DOI/PMID"检查。"""
    ids = set()

    def scan(node):
        if isinstance(node, dict):
            for k, v in node.items():
                lk = str(k).lower()
                if lk == "doi" and isinstance(v, str):
                    ids.add(("doi", v.lower().replace("https://doi.org/", "").strip()))
                elif lk in ("pmid", "pmcid") and isinstance(v, (str, int)):
                    ids.add((lk, str(v).strip().upper()))
                else:
                    scan(v)
        elif isinstance(node, list):
            for v in node:
                scan(v)

    scan(case)
    raw_dir = os.path.join(work_dir, "raw")
    if os.path.isdir(raw_dir):
        for fn in sorted(os.listdir(raw_dir)):
            if fn.endswith(".json"):
                try:
                    scan(_load(os.path.join(raw_dir, fn)))
                except Exception:
                    pass
    return ids


def validate(case_path, out_dir, work_dir=None):
    work_dir = work_dir or out_dir
    checks = []

    def add(cid, name, ok, detail=""):
        checks.append({"id": cid, "name": name, "ok": bool(ok), "detail": detail})

    rp = os.path.join(out_dir, "result.json")
    if not os.path.exists(rp):
        add("C0", "result.json 存在", False, "未找到 result.json")
        return {"passed": False, "checks": checks}
    case = _load(case_path) if os.path.exists(case_path) else {}
    result = _load(rp)
    add("C0", "result.json 可解析", True, os.path.basename(rp))

    cid = result.get("case_id")
    expect = case.get("case_id") or case.get("id")
    add("C1", "case_id 与案例一致", (not expect) or cid == expect, f"result={cid} case={expect}")

    container = (result.get("contract") or {}).get("container", "results")
    recs = result.get(container)
    add("C2", f"容器字段 {container} 为列表", isinstance(recs, list), f"type={type(recs).__name__}")
    recs = recs or []
    add("C3", "记录数与 summary 一致",
        result.get("summary", {}).get("n_records") == len(recs),
        f"summary={result.get('summary', {}).get('n_records')} actual={len(recs)}")

    # 契约字段齐全
    need = (result.get("contract") or {}).get("fields") or []
    lacking = []
    for i, r in enumerate(recs):
        miss = [f for f in need if f not in r]
        if miss:
            lacking.append({"index": i, "missing": miss})
    add("C4", "每条记录含契约字段", not lacking, json.dumps(lacking[:3], ensure_ascii=False))

    # 不造假标识符
    known = _collect_identifiers(case, work_dir)
    bad = []
    for r in recs:
        d = (r.get("doi") or "")
        if d and ("doi", str(d).lower()) not in known:
            bad.append({"doi": d, "reason": "原始响应中不存在"})
    add("C5", "DOI 均可回溯到原始响应", not bad, json.dumps(bad[:5], ensure_ascii=False))

    # 溯源完整性
    ev_path = os.path.join(out_dir, "evidence.json")
    if not os.path.exists(ev_path):
        ev_path = os.path.join(out_dir, "evidence.jsonl")
    ev_ids = set()
    chain_ok = 0
    if os.path.exists(ev_path):
        with open(ev_path, "r", encoding="utf-8") as f:
            raw = f.read()
        if ev_path.endswith(".json"):
            for e in json.loads(raw or "[]"):
                ev_ids.add(e.get("merged_id"))
                if e.get("chain"):
                    chain_ok += 1
        else:
            for line in raw.splitlines():
                line = line.strip()
                if not line:
                    continue
                e = json.loads(line)
                ev_ids.add(e.get("merged_id"))
                if e.get("chain"):
                    chain_ok += 1
    add("C6", "evidence.json 覆盖全部记录",
        len(ev_ids) == len(recs) and len(recs) > 0, f"evidence={len(ev_ids)} records={len(recs)}")
    add("C7", "每条记录有来源链",
        chain_ok == len(recs) and len(recs) > 0, f"with_chain={chain_ok}/{len(recs)}")

    # 状态诚实
    gaps_high = result.get("summary", {}).get("n_gaps_high", 0)
    if gaps_high and result.get("status") == "complete":
        add("C8", "存在高危缺口时状态不为 complete", False,
            f"n_gaps_high={gaps_high} status=complete")
    else:
        add("C8", "状态与缺口一致", True, f"status={result.get('status')} gaps_high={gaps_high}")

    # 可重复性：记录顺序稳定（按 evidence_ref 升序）
    # 可重复性：结果按相关性 rank 排序且 rank 连续；没有 rank 时退化为 ID 升序
    ranks = [r.get("rank") for r in recs]
    refs = [r.get("evidence_ref") for r in recs]
    if all(isinstance(x, int) for x in ranks) and ranks:
        ordered = ranks == list(range(1, len(ranks) + 1))
        add("C9", "记录顺序稳定（按相关性 rank 连续升序）", ordered, f"first={ranks[:3]}")
    else:
        add("C9", "记录顺序稳定（按 ID 升序）",
            refs == sorted([x for x in refs if x]) or len(refs) < 2, f"first={refs[:3]}")

    # 单源记录必须被标注
    n_single = result.get("summary", {}).get("n_single_source", 0)
    has_single_gap = any(g.get("type") == "single_source_records" for g in result.get("gaps", []))
    add("C10", "单源记录已显式标注", (n_single == 0) or has_single_gap,
        f"n_single={n_single} gap_declared={has_single_gap}")

    digest = hashlib.sha1(json.dumps([r.get("evidence_ref") for r in recs],
                                     ensure_ascii=False).encode("utf-8")).hexdigest()[:12]
    add("C11", "结果指纹已生成", True, f"digest={digest}")

    passed = all(c["ok"] for c in checks)
    return {"passed": passed, "checks": checks, "digest": digest,
            "n_records": len(recs), "container": container,
            "failed": [c for c in checks if not c["ok"]]}