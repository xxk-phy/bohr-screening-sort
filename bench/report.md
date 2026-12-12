# 同条件对照：基础做法 vs bohr-federated-search

数据来自 `bench/cases/` 下的真实响应快照：OpenAlex（JSON）+ Europe PMC（JSON）+ arXiv（Atom），
抓取时间与 endpoint 写在各 `case.json` 的 `provenance.sources` 里。
基础做法 = 取回后原样相加，只按 DOI/题名做最粗去重；本 Skill = 归一+身份判定+合并+覆盖+自检。

| 案例 | 原始记录 | 基础做法去重后 | 本 Skill 唯一记录 | 跨库交叉 | 来源可追溯 | 高危缺口 | 自检 |
|---|---|---|---|---|---|---|---|
| 01-qfi-flow | 45 | 45 | 45 | 0 | 1.0 | 0 | passed |
| 02-metrology-nonmarkov | 25 | 25 | 24 | 1 | 1.0 | 0 | passed |
| 03-perovskite | 25 | 25 | 25 | 0 | 1.0 | 0 | passed |
| 04-qfi-broad | 45 | 45 | 44 | 0 | 1.0 | 0 | passed |
| 05-known-paper | 22 | 21 | 20 | 1 | 1.0 | 0 | passed |

五案例合计：162 条原始响应，基线只去重 1 条；本 Skill 合并 4 条，多出的 3 条全部是无 DOI 的同文（arXiv 预印本与期刊版、或库内重复），只靠题名精确/近似+年份+作者才能判定；同时把来源可追溯率从 0 提到 100%。


复跑：`python bench/build_bench.py` 抓快照，`python bench/run_bench.py` 出表。
（提交包为控制体积未内含 `cases/` 原始快照，跑一次 `build_bench.py` 即可重建同一批输入。）
