#!/usr/bin/env python3
"""ARM 入口：把本 Skill 在给定案例上跑一遍，产出 /app/output 下的结果。

设计成"永不崩"：
  · 有 /input/case.json 就跑它；没有就跑 examples/case_min.json（示例，不是正式案例）；
  · 任何一步失败都记录在 run.log 并以非零退出码返回，但先把已完成的部分落盘；
  · 不联网优先（--offline），避免沙箱无外网时把时间耗在超时上。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CLI = os.path.join(ROOT, "scripts", "fs_cli.py")

WORK = os.environ.get("FEDSEARCH_WORK", "/app/work")
OUT = os.environ.get("FEDSEARCH_OUT", "/app/output")
CANDIDATE_CASES = [
    "/input/case.json",
    os.path.join(ROOT, "examples", "case_min.json"),
]


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line)
    os.makedirs(WORK, exist_ok=True)
    with open(os.path.join(WORK, "run.log"), "a", encoding="utf-8") as f:
        f.write(line + "\n")


def pick_case():
    for p in CANDIDATE_CASES:
        if os.path.exists(p):
            return p
    return None


def main():
    os.makedirs(WORK, exist_ok=True)
    os.makedirs(OUT, exist_ok=True)
    case = pick_case()
    if not case:
        log("no case.json found at /input/case.json or examples/case_min.json")
        json.dump({"case_id": None, "status": "failed",
                   "reason": "未找到案例输入；本 Skill 需要 /input/case.json"},
                  open(os.path.join(OUT, "result.json"), "w", encoding="utf-8"),
                  ensure_ascii=False, indent=2)
        return 2

    log(f"case = {case}")
    demo = case.endswith("case_min.json")
    if demo:
        log("using bundled DEMO case (examples/case_min.json) — 仅用于自检，不是正式案例结果")

    cmd = [sys.executable, CLI, "all", "--case", case, "--work", WORK, "--out", OUT, "--offline"]
    log("run: " + " ".join(cmd))
    t0 = time.monotonic()
    r = subprocess.run(cmd, capture_output=True, text=True)
    elapsed = time.monotonic() - t0
    tail = (r.stdout or "")[-4000:]
    log(f"exit={r.returncode} wall={elapsed:.2f}s")
    if tail:
        log("stdout_tail:\n" + tail)
    if r.stderr:
        log("stderr_tail:\n" + r.stderr[-2000:])

    # 把示例运行的结果标成 demo，避免被当成正式案例输出
    rp = os.path.join(OUT, "result.json")
    if os.path.exists(rp):
        try:
            d = json.load(open(rp, encoding="utf-8"))
            out_bytes = sum(os.path.getsize(os.path.join(OUT, f))
                            for f in os.listdir(OUT) if os.path.isfile(os.path.join(OUT, f)))
            d["execution_budget"] = {
                "model_requests": 0,
                "wall_seconds": round(elapsed, 3),
                "output_bytes": out_bytes,
                "python": sys.version.split()[0],
                "dependencies": "标准库 only（requirements.txt 为空声明）",
                "note": ("合并、去重、判定、筛选全为确定性代码，运行期不调用模型；"
                         "同一输入重复运行结果逐字节一致"),
            }
            if demo:
                d["is_demo_run"] = True
                d["demo_note"] = ("本次运行使用随包示例 examples/case_min.json，"
                                  "结果只用于验证流程，不是赛事正式案例的输出")
            json.dump(d, open(rp, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
            log(f"result.json ok: n_records={d.get('summary', {}).get('n_records')} status={d.get('status')}")
        except Exception as e:  # noqa: BLE001
            log(f"result.json post-process failed: {e}")
    return r.returncode


if __name__ == "__main__":
    sys.exit(main())