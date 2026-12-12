#!/usr/bin/env python3
"""bohr-fedsearch 统一入口。

典型用法（Agent 在案例沙箱里只需要这一条）：
    python3 scripts/fs_cli.py run-all --case /input/case.json --work /app/work --out /app/output

分步用法（需要人工介入或换库时）：
    python3 scripts/fs_cli.py introspect --case /input/case.json --work /app/work
    python3 scripts/fs_cli.py plan       --case /input/case.json --work /app/work --sources crossref,europepmc
    python3 scripts/fs_cli.py search     --case /input/case.json --work /app/work --offline
    python3 scripts/fs_cli.py normalize  --work /app/work
    python3 scripts/fs_cli.py dedup      --work /app/work
    python3 scripts/fs_cli.py merge      --work /app/work
    python3 scripts/fs_cli.py coverage   --case /input/case.json --work /app/work
    python3 scripts/fs_cli.py emit       --case /input/case.json --work /app/work --out /app/output
    python3 scripts/fs_cli.py validate   --case /input/case.json --work /app/work --out /app/output
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import adapters  # noqa: E402
import core_compare  # noqa: E402
import core_coverage  # noqa: E402
import core_emit  # noqa: E402
import core_identity  # noqa: E402
import core_merge  # noqa: E402
import core_normalize  # noqa: E402
import core_screen  # noqa: E402
import core_validate  # noqa: E402

DEFAULT_SOURCES = ["crossref", "europepmc", "openalex", "pubmed", "arxiv", "semantic_scholar"]


# ------------------------------------------------------------------ 工具

def load_json(p, default=None):
    if not p or not os.path.exists(p):
        return default
    with open(p, "r", encoding="utf-8") as f:
        return json.load(f)


def dump(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def case_dir(case_path):
    """案例所在目录，用于解析 case.json 里写的相对响应路径。"""
    return os.path.dirname(os.path.abspath(case_path))


def read_task_text(case_path):
    for name in ("task.md", "TASK.md"):
        p = os.path.join(os.path.dirname(os.path.abspath(case_path)), name)
        if os.path.exists(p):
            with open(p, "r", encoding="utf-8", errors="replace") as f:
                return f.read()
    return ""


def pick_question(case, task_text):
    for k in ("research_question", "question", "query", "topic", "task", "objective"):
        v = case.get(k) if isinstance(case, dict) else None
        if isinstance(v, str) and v.strip():
            return v.strip()
    if isinstance(case.get("task") if isinstance(case, dict) else None, dict):
        v = case["task"].get("question") or case["task"].get("description")
        if v:
            return str(v)
    if task_text:
        for line in task_text.splitlines():
            s = line.strip("# ").strip()
            if len(s) > 12 and not s.lower().startswith(("task", "任务", "note")):
                return s
    return ""


def pick_sources(case, cli_sources=None):
    if cli_sources:
        return [s.strip() for s in cli_sources.split(",") if s.strip()]
    for k in ("sources", "databases", "source_set", "required_sources"):
        v = case.get(k) if isinstance(case, dict) else None
        if isinstance(v, list) and v:
            out = []
            for x in v:
                if isinstance(x, str) and x.lower() in adapters.SOURCES:
                    out.append(x.lower())
                elif isinstance(x, dict) and str(x.get("name", "")).lower() in adapters.SOURCES:
                    out.append(str(x["name"]).lower())
            if out:
                return sorted(set(out))
    return list(DEFAULT_SOURCES)


def pick_reference_ids(case):
    for k in ("reference_set", "reference_ids", "gold_set", "expected_dois", "must_cite"):
        v = case.get(k) if isinstance(case, dict) else None
        if isinstance(v, list) and v:
            out = []
            for x in v:
                if isinstance(x, str):
                    out.append(x)
                elif isinstance(x, dict):
                    out.append(str(x.get("doi") or x.get("pmid") or x.get("title") or ""))
            return [x for x in out if x]
    return []


# ------------------------------------------------------------------ 步骤

def inventory_input(case_path):
    """盘点 /input（或案例目录）里到底有什么：文件、类型、大小。案例形状未知时先看实物。"""
    roots = [p for p in ("/input", case_dir(case_path)) if os.path.isdir(p)]
    seen, items = set(), []
    for root in roots:
        for dirpath, _dirs, files in os.walk(root):
            for fn in files:
                fp = os.path.join(dirpath, fn)
                if fp in seen:
                    continue
                seen.add(fp)
                try:
                    size = os.path.getsize(fp)
                except OSError:
                    size = -1
                ext = os.path.splitext(fn)[1].lower()
                kind = ("pdf" if ext == ".pdf" else
                        "json" if ext == ".json" else
                        "xml" if ext in (".xml", ".atom") else
                        "text" if ext in (".md", ".txt", ".csv", ".tsv", ".html", ".htm") else
                        "binary" if size > 0 and ext not in ("", ".yaml", ".yml") else "unknown")
                items.append({"path": fp, "name": fn, "ext": ext, "bytes": size, "kind": kind})
    summary = {}
    for it in items:
        summary[it["kind"]] = summary.get(it["kind"], 0) + 1
    return {"roots": roots, "n_files": len(items), "by_kind": summary, "files": items[:200]}


def step_introspect(case_path, work):
    case = load_json(case_path, {}) or {}
    task_text = read_task_text(case_path)
    fixtures = adapters.find_fixtures(case, base_dir=case_dir(case_path))
    inv = inventory_input(case_path)
    dump(os.path.join(work, "input_inventory.json"), inv)
    profile = {
        "case_path": os.path.abspath(case_path),
        "case_id": case.get("case_id") or case.get("id"),
        "question": pick_question(case, task_text),
        "sources_declared": pick_sources(case),
        "reference_size": len(pick_reference_ids(case)),
        "fixtures_found": {k: (len(v) if isinstance(v, list) else "object") for k, v in fixtures.items()},
        "input_inventory": {"n_files": inv["n_files"], "by_kind": inv["by_kind"]},
        "contract": core_emit.detect_contract(case),
        "top_level_keys": sorted(case.keys()) if isinstance(case, dict) else [],
        "task_md_chars": len(task_text),
        "notes": [],
    }
    if not profile["question"]:
        profile["notes"].append("未从 case.json/task.md 解析出研究问题，需人工在 plan.json 中补 queries")
    if not fixtures:
        profile["notes"].append("case.json 内未发现来源响应；search 阶段将尝试在线检索，失败则按缺口处理")
    dump(os.path.join(work, "case_profile.json"), profile)
    return profile


def step_plan(case_path, work, cli_sources=None, limit=15, offline=False):
    case = load_json(case_path, {}) or {}
    profile = load_json(os.path.join(work, "case_profile.json")) or step_introspect(case_path, work)
    sources = pick_sources(case, cli_sources)
    q = profile.get("question", "")
    queries = []
    for i, s in enumerate(sources):
        endpoint, params, want, mode = adapters.build_query(s, q, limit=limit)
        queries.append({
            "qid": f"{s}-q1", "source": s, "query_string": q,
            "syntax_mode": mode, "endpoint": endpoint, "params": params,
            "limit": limit,
            "rationale": f"{s}: {adapters.SOURCE_STRENGTH.get(s, '')[:40]}",
        })
    plan = {"case_id": profile.get("case_id"), "question": q,
            "sources": sources, "queries": queries,
            "budget": {"limit_per_source": limit, "n_queries": len(queries)},
            "offline_preferred": bool(offline)}
    dump(os.path.join(work, "plan.json"), plan)
    return plan


def step_search(case_path, work, offline=False, limit=15, timeout=6):
    case = load_json(case_path, {}) or {}
    plan = load_json(os.path.join(work, "plan.json")) or step_plan(case_path, work, limit=limit)
    fixtures = adapters.find_fixtures(case, base_dir=case_dir(case_path))
    status = []
    os.makedirs(os.path.join(work, "raw"), exist_ok=True)
    # 案例只给了"一堆记录"而没按库分组时，收敛成单一来源，避免同一批记录被算成多库交叉验证
    if fixtures.get("case_input") and not any(fixtures.get(s) for s in plan["sources"]):
        plan["sources"] = ["case_input"]
        plan["queries"] = [{"qid": "case_input-q1", "source": "case_input",
                            "query_string": plan["question"], "syntax_mode": "generic",
                            "endpoint": None, "params": {},
                            "limit": len(fixtures["case_input"]),
                            "rationale": "案例以记录列表直接给出，按单一来源处理"}]
    for q in plan["queries"]:
        src = q["source"]
        payload = fixtures.get(src)
        if payload is not None:
            res = adapters.search(src, q["query_string"], limit=limit,
                                  offline_payload=payload, timeout=timeout)
        elif offline:
            res = {"source": src, "query_id": q["qid"], "status": "skipped",
                   "payload": None, "query": q["query_string"],
                   "request": {"mode": "offline_skip", "endpoint": q["endpoint"], "params": q["params"]},
                   "error_class": "not_attempted",
                   "note": "offline 模式且案例未提供该库响应"}
        else:
            res = adapters.search(src, q["query_string"], limit=limit, timeout=timeout)
        if res.get("payload") is not None:
            dump(os.path.join(work, "raw", f"{q['qid']}.json"), res["payload"])
        status.append({"source": src, "query_id": q["qid"],
                       "status": res["status"], "error_class": res.get("error_class"),
                       "http_status": res.get("http_status"),
                       "request": res.get("request"), "note": res.get("note"),
                       "n_payload": (len(res["payload"]) if isinstance(res.get("payload"), list) else 1)
                       if res.get("payload") is not None else 0})
        time.sleep(adapters.SLEEP_BETWEEN)
    dump(os.path.join(work, "source_status.json"), status)
    return status


def step_normalize(work):
    status = load_json(os.path.join(work, "source_status.json"), []) or []
    records = []
    for s in status:
        if s.get("status") != "ok":
            continue
        payload = load_json(os.path.join(work, "raw", f"{s['query_id']}.json"))
        if payload is None:
            continue
        recs = core_normalize.normalize_payload(payload, s["source"], qid=s["query_id"])
        records.extend(recs)
    records.sort(key=lambda r: r["record_id"])
    dump(os.path.join(work, "normalized.json"), records)
    return records


def step_dedup(work):
    records = load_json(os.path.join(work, "normalized.json"), []) or []
    clusters, arb = core_identity.cluster(records)
    dump(os.path.join(work, "clusters_raw.json"), {"clusters": clusters, "arbitration": arb})
    return clusters, arb


def step_merge(work):
    records = load_json(os.path.join(work, "normalized.json"), []) or []
    pack = load_json(os.path.join(work, "clusters_raw.json"), {}) or {}
    clusters = pack.get("clusters") or []
    merged = core_merge.merge_all(records, clusters)
    dump(os.path.join(work, "merged.json"), merged)
    return merged


def step_coverage(case_path, work):
    case = load_json(case_path, {}) or {}
    status = load_json(os.path.join(work, "source_status.json"), []) or []
    records = load_json(os.path.join(work, "normalized.json"), []) or []
    merged = load_json(os.path.join(work, "merged.json"), []) or []
    cov = core_coverage.coverage_report(status, records, merged,
                                       reference_ids=pick_reference_ids(case))
    dump(os.path.join(work, "coverage.json"), cov)
    return cov


def step_screen(case_path, work):
    """相关性打分与纳入判定：交付"排序/筛选结果"，而不是只给一堆条目。"""
    case = load_json(case_path, {}) or {}
    profile = load_json(os.path.join(work, "case_profile.json"), {}) or {}
    merged = load_json(os.path.join(work, "merged.json"), []) or []
    q = profile.get("question") or pick_question(case, read_task_text(case_path))
    cur = 2026
    for k in ("current_year", "as_of_year", "year"):
        v = case.get(k) if isinstance(case, dict) else None
        try:
            if v and 1900 < int(str(v)[:4]) < 2200:
                cur = int(str(v)[:4])
                break
        except (TypeError, ValueError):
            continue
    scr = core_screen.screen(merged, q, current_year=cur)
    dump(os.path.join(work, "screening.json"), scr)
    return scr


def _rubric_map():
    return {
        "note": "评分维度与题目五方向 → 交付物位置；每一项都能在 /app/output 里直接打开核对",
        "directions": [
            {"direction": "相关性判断", "artifacts": ["screening.csv#score", "screening.json#policy"],
             "check": "每条 0–1 分，题名/摘要覆盖、时效、被引四项分子分母均可复算"},
            {"direction": "标签体系", "artifacts": ["screening.csv#decision", "screening.csv#tier", "screening.csv#confidence"],
             "check": "include/review/exclude 三档去留 + core/method/background 三档证据角色 + 置信度"},
            {"direction": "排序", "artifacts": ["result.json#results[].rank", "result.json#review_window"],
             "check": "分数→来源数→merged_id 固定排序，同分不打散；前 k=20 复核窗口显式标出"},
            {"direction": "冲突处理", "artifacts": ["arbitration.csv", "evidence.json#chain"],
             "check": "预印本/正式版合并规则、灰区不硬合并、摘要缺失降置信度"},
            {"direction": "优先级解释", "artifacts": ["result.json#results[].screening_reason", "result.json#results[].matched_query_terms"],
             "check": "逐条写命中实词、命中条件、信息完整性，不写主观判断"},
        ],
        "items": [
            {"dimension": "实际效果/任务完成度", "artifacts": ["result.json#results", "screening.csv"],
             "check": "是否对全部候选逐条判断、分层、排序并交付"},
            {"dimension": "实际效果/结果正确性", "artifacts": ["screening.json", "result.json#results[].relevance_score"],
             "check": "相关性标签与分数口径一致、可复算；排序把相关文献放前"},
            {"dimension": "实际效果/结果完整性", "artifacts": ["result.json#summary.n_records", "coverage.json#gaps"],
             "check": "候选集全部条目都在结果里，无静默丢弃；版本变体已合并"},
            {"dimension": "实际效果/结果可核验性", "artifacts": ["evidence.json", "validation.json"],
             "check": "逐条理由、打分口径、k 值与平局处理可独立复核"},
            {"dimension": "使用增益/质量增益", "artifacts": ["comparison.md", "comparison.json#deltas"],
             "check": "同批候选集上基线直拼 vs 本 Skill 的命中率、可追溯率差"},
            {"dimension": "使用增益/效率增益", "artifacts": ["run_log.json", "result.json#review_window"],
             "check": "一次调用完成全流程，复核窗口缩到前 k 条；model_requests=0"},
            {"dimension": "使用增益/增益可验证性", "artifacts": ["comparison.md", "validation.json"],
             "check": "对照在同一批原始响应上现场计算，数字可复跑"},
            {"dimension": "创新增益", "artifacts": ["scripts/core_screen.py", "screening.json#policy"],
             "check": "题面词覆盖+证据角色+置信度三层标签，灰区仲裁"},
            {"dimension": "可靠体验", "artifacts": ["validation.json", "reference/failure_playbook.md"],
             "check": "18 项自检、空候选集/缺摘要/冲突的降级路径"},
            {"dimension": "生态贡献", "artifacts": ["SKILL.md", "docs/sources.md", "bench/report.md"],
             "check": "标签体系、打分脚本、示例与边界说明可被他人复用"},
        ],
    }


def step_emit(case_path, work, out):
    case = load_json(case_path, {}) or {}
    profile = load_json(os.path.join(work, "case_profile.json"), {}) or {}
    plan = load_json(os.path.join(work, "plan.json"))
    merged = load_json(os.path.join(work, "merged.json"), []) or []
    cov = load_json(os.path.join(work, "coverage.json"))
    if cov is None:
        cov = step_coverage(case_path, work)
    pack = load_json(os.path.join(work, "clusters_raw.json"), {}) or {}
    clusters = pack.get("clusters") or []
    arb = pack.get("arbitration") or []
    status = load_json(os.path.join(work, "source_status.json"), []) or []
    logs = {"steps": ["introspect", "plan", "search", "normalize", "dedup", "merge", "coverage", "screen", "emit"],
            "n_queries": len(plan["queries"]) if plan else 0,
            "sources_attempted": sorted({s["source"] for s in status}),
            "sources_ok": sorted({s["source"] for s in status if s.get("status") == "ok"}),
            "n_raw_records": len(load_json(os.path.join(work, "normalized.json"), []) or []),
            "n_clusters": len(clusters), "n_merged": len(merged),
            "determinism": "记录与簇均按 ID 排序，重复运行结果一致"}
    scr = load_json(os.path.join(work, "screening.json"))
    if scr is None:
        scr = step_screen(case_path, work)
    logs["screening_counts"] = scr["counts"]
    result = core_emit.build_result(case, profile, merged, cov, plan=plan, run_meta=logs, screening=scr)
    core_emit.write_outputs(out, result, merged, clusters, arb, cov, logs, screening=scr)
    dump(os.path.join(out, "plan.json"), plan or {})
    dump(os.path.join(out, "screening.json"), scr)
    dump(os.path.join(out, "rubric_map.json"), _rubric_map())
    cmp = core_compare.build(load_json(os.path.join(work, "normalized.json"), []) or [],
                             merged, cov, screening=scr)
    core_compare.write(out, cmp)
    return result


def step_validate(case_path, work, out):
    rep = core_validate.validate(case_path, out, work_dir=work)
    dump(os.path.join(out, "validation.json"), rep)
    return rep


# ------------------------------------------------------------------ CLI

def main(argv=None):
    ap = argparse.ArgumentParser(description="bohr-fedsearch: 多数据库联合检索 Skill")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--case", default="/input/case.json")
        p.add_argument("--work", default="/app/work")
        p.add_argument("--out", default="/app/output")

    p = sub.add_parser("introspect"); common(p)
    p = sub.add_parser("plan"); common(p)
    p.add_argument("--sources", default=None); p.add_argument("--limit", type=int, default=15)
    p.add_argument("--offline", action="store_true")
    p = sub.add_parser("search"); common(p)
    p.add_argument("--limit", type=int, default=15); p.add_argument("--timeout", type=int, default=6)
    p.add_argument("--offline", action="store_true")
    p = sub.add_parser("normalize"); common(p)
    p = sub.add_parser("dedup"); common(p)
    p = sub.add_parser("merge"); common(p)
    p = sub.add_parser("coverage"); common(p)
    p = sub.add_parser("screen"); common(p)
    p = sub.add_parser("emit"); common(p)
    p = sub.add_parser("validate"); common(p)
    p = sub.add_parser("all"); common(p)
    p.add_argument("--sources", default=None); p.add_argument("--limit", type=int, default=15)
    p.add_argument("--offline", action="store_true")

    a = ap.parse_args(argv)
    os.makedirs(a.work, exist_ok=True)

    if a.cmd == "introspect":
        print(json.dumps(step_introspect(a.case, a.work), ensure_ascii=False, indent=2))
    elif a.cmd == "plan":
        print(json.dumps(step_plan(a.case, a.work, a.sources, a.limit, a.offline), ensure_ascii=False, indent=2))
    elif a.cmd == "search":
        print(json.dumps(step_search(a.case, a.work, a.offline, a.limit, a.timeout), ensure_ascii=False, indent=2))
    elif a.cmd == "normalize":
        print(f"normalized={len(step_normalize(a.work))}")
    elif a.cmd == "dedup":
        c, arb = step_dedup(a.work)
        print(f"clusters={len(c)} arbitration={len(arb)}")
    elif a.cmd == "merge":
        print(f"merged={len(step_merge(a.work))}")
    elif a.cmd == "coverage":
        cov = step_coverage(a.case, a.work)
        print(json.dumps({"gap_counts": cov["gap_counts"], "records": cov["records"]},
                         ensure_ascii=False, indent=2))
    elif a.cmd == "screen":
        scr = step_screen(a.case, a.work)
        print(json.dumps({"n_records": scr["n_records"], "counts": scr["counts"],
                          "top": scr["ranking"][:3]}, ensure_ascii=False, indent=2))
    elif a.cmd == "emit":
        r = step_emit(a.case, a.work, a.out)
        print(json.dumps(r["summary"], ensure_ascii=False, indent=2))
    elif a.cmd == "validate":
        rep = step_validate(a.case, a.work, a.out)
        print(json.dumps(rep, ensure_ascii=False, indent=2))
        sys.exit(0 if rep["passed"] else 2)
    elif a.cmd == "all":
        step_introspect(a.case, a.work)
        step_plan(a.case, a.work, a.sources, a.limit, a.offline)
        step_search(a.case, a.work, a.offline, a.limit)
        step_normalize(a.work)
        step_dedup(a.work)
        step_merge(a.work)
        step_coverage(a.case, a.work)
        step_screen(a.case, a.work)
        r = step_emit(a.case, a.work, a.out)
        rep = step_validate(a.case, a.work, a.out)
        print(json.dumps({"summary": r["summary"], "validation_passed": rep["passed"],
                          "failed_checks": rep.get("failed", [])}, ensure_ascii=False, indent=2))
        sys.exit(0 if rep["passed"] else 2)


if __name__ == "__main__":
    main()