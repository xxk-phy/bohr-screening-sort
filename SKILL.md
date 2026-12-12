---
name: bohr-screening-sort
description: 文献筛选与智能排序。对候选文献逐条做相关性判断与分层标签（保留/待定/排除，核心证据/方法参考/背景资料），给出可解释的优先序、命中词、置信度与逐条理由，处理预印本与正式版重复、摘要缺失、同分并列与跨主题混排，并保留每条记录到原始响应的回溯链。适用于科研检索后的初筛、排序与人工复核辅助。
---

# 文献筛选与智能排序（Screening & Ranking）

## 这个 Skill 解决什么

检索回来 200 条，人真正要看的是前 20 条；但基础 Agent 给的顺序通常按"标题里有没有关键词"排，于是出现四种失效：标题命中当相关、综述与原始研究混排、预印本与正式版当两篇、只有顺序没有理由。人工初筛成本没有下降，只是从"翻 200 条"变成"翻 200 条且不信任顺序"。

本 Skill 把初筛做成可复核的四层交付：

1. **相关性判断（概念对齐，不是字符串包含）**：先把研究问题拆成概念组（实词 + 内置同义词/缩写/中英对照表，可增补），再逐条比对；题名命中权重 1.0、仅摘要命中 0.6，得到 `concept_coverage`，并记下命中位置的原句片段 `facet_evidence`，别人可以拿着片段回原文复核；
2. **分层标签**：`include / review / exclude` 三档决定去留（对应"保留 / 待定 / 排除"），`核心证据 / 方法参考 / 背景资料` 标注证据角色；撤稿、更正、勘误、关注声明、评论、社论、致编辑信一律 `exclude` 并记原因码 R5；
3. **可解释排序**：先按档位（include > review > exclude），再按概念覆盖 → 来源数 → 综合分 → `merged_id` 兜底；每条给 `rank`、分数、命中概念、置信度与逐条理由，平局规则固定；
4. **冲突与缺口**：预印本/正式版重复、同一研究多篇报道、摘要缺失、字段冲突、候选集为空、单源记录，逐类写明处置。

## 何时用 / 不用

用：任务给了候选集或各库原始响应，要求"筛选 / 排序 / 相关性判断 / 初筛 / 优先级 / 纳排辅助"。
不用：全文阅读、正式系统综述纳排（需双人独立标注）、底层数据库接入、论文写作。

## 30 秒上手

```bash
SKILL_DIR=/skills/weekly-skill
[ -f "$SKILL_DIR/scripts/fs_cli.py" ] || SKILL_DIR=$(dirname "$(dirname "$(find / -name fs_cli.py -path '*/scripts/*' 2>/dev/null | head -1)")")
PY=python3; command -v python3 >/dev/null 2>&1 || PY=python

# 一条命令：归一 → 身份合并 → 相关性打分 → 分层 → 排序 → 覆盖/缺口 → 产出 → 自检
"$PY" "$SKILL_DIR/scripts/fs_cli.py" all --case /input/case.json --work /app/work --out /app/output --offline
```

产物在 `/app/output`；先看 `result.json` 与 `validation.json`，`passed=false` 就按 `failed[].detail` 修，不要直接交。

分步执行（每步留中间产物，便于复核）：

```bash
"$PY" "$SKILL_DIR/scripts/fs_cli.py" introspect --case /input/case.json --work /app/work
"$PY" "$SKILL_DIR/scripts/fs_cli.py" normalize  --work /app/work
"$PY" "$SKILL_DIR/scripts/fs_cli.py" dedup      --work /app/work
"$PY" "$SKILL_DIR/scripts/fs_cli.py" merge      --work /app/work
"$PY" "$SKILL_DIR/scripts/fs_cli.py" screen     --case /input/case.json --work /app/work
"$PY" "$SKILL_DIR/scripts/fs_cli.py" coverage   --case /input/case.json --work /app/work
"$PY" "$SKILL_DIR/scripts/fs_cli.py" emit       --case /input/case.json --work /app/work --out /app/output
"$PY" "$SKILL_DIR/scripts/fs_cli.py" validate   --case /input/case.json --work /app/work --out /app/output
```

`--offline` 只用案例自带响应，不发网络请求（沙箱推荐默认加）。

## 输入

- `/input/case.json`：`research_question` / `sources` / `source_responses`（可内联，也可以是文件路径）/ `output_contract` / `reference_set`。
- 没有 case.json 时按 `reference/failure_playbook.md`「案例缺 case.json」一节拼最小案例。
- 字段形状未知也能跑：`adapters.find_fixtures()` 递归识别 `results_by_source / sources / hits / records / retrieval` 等键，遇到不认识的形状会捞出"像文献记录"的 dict 作为单一来源。

## 判定口径（全部可复算）

研究问题先拆成**概念组**：内置同义词/缩写/中英对照表（quantum fisher information ↔ QFI ↔ 量子费舍尔信息、non-Markovian ↔ 非马尔可夫 等），其余实词各自成组，上限 14 组，可增补。

\[ \text{concept\_coverage} = \frac{\sum w_{\text{hit}}}{\#\text{concepts}},\quad w_{\text{hit}} \in \{1.0\ (\text{题名}),\ 0.6\ (\text{仅摘要})\} \]

综合分（只用于同档内微调，不改档位）：

\[ \text{score} = 0.70\,\text{coverage} + 0.10\,r_{\text{recency}} + 0.10\,r_{\text{cites}} + 0.10\,\min(1, n_{\text{sources}}/3) \]

- \(r_{\text{recency}} = \max(0, 1-(2026-\text{year})/30)\)，缺年份记 0；
- \(r_{\text{cites}} = \min(1, \ln(1+\text{cites})/\ln 201)\)，缺被引记 0；
- 每条同时记录 `facet_evidence`：概念名、命中位置、命中的具体词形、原句前后 60 字片段。

三档去留：

| 标签 | 条件 | 含义 |
|---|---|---|
| include（保留） | 概念覆盖 ≥0.55 且命中概念 ≥2 | 直接相关，进候选集 |
| review（待定） | 未达 include，但概念覆盖 ≥0.15 或至少命中 1 个概念 | 间接相关，交人工确认 |
| exclude（排除） | 概念覆盖 <0.15 且零命中 | 不相关 |
| exclude（硬排除） | 命中负向信号：撤稿/撤回/勘误/更正/关注声明/评论/社论/致编辑信/书评 | 无论覆盖多少都排除，原因码 R5 |

**不丢弃任何记录**：exclude 也留在 `result.json` 与 `screening.csv` 里，只打标签。筛掉等于掩盖漏检。

证据角色（四值，与档位联动）：

- `核心证据`：include 且非综述、非方法类；
- `方法参考`：含方法/框架/算法/流程类表述；
- `背景资料`：综述、荟萃分析、展望类；
- `排除`：不相关或负向信号。

原因码：R1 直接相关 / R3 方向有关转待定 / R4 未命中 / R5 负向信号 / R6 缺摘要 / R7 综述背景 / R8 方法参考。规则全文见 `reference/screening_rules.md`。

置信度：`high`（有摘要且覆盖 ≥0.60、命中 ≥2 概念）/ `medium`（有摘要，或仅题名命中多个概念）/ `low`（缺摘要且命中少），另给 `confidence_reason`。`low` 一律建议人工复核，不直接当结论。

## 排序与 k 值

排序键固定为：**档位（include > review > exclude）→ 概念覆盖降序 → 来源数降序 → 综合分降序 → merged_id 升序**。同一输入重复运行，顺序逐字节一致；同分不会被随机打散。

默认复核窗口 \(k=20\)：前 20 条是"用户真正会看的位置"，`result.json` 的 `review_window` 字段标出这 20 条的 merged_id；k 可按案例在 case.json 的 `top_k` 覆盖。报告里同时给出"关键文献是否落在前 k"的检查项。

## 冲突处理

| 情形 | 规则 |
|---|---|
| 预印本与正式版 | DOI 精确匹配 → 合并；无 DOI 走"题名相似 ≥0.92 + 年份差 ≤1 + 作者重叠"；合并后保留 `versions[]` 与各自来源 |
| 同一研究多篇报道 | 题名相似 0.72–0.92 视为灰区，不自动合并，进 `arbitration.csv` 交人工 |
| 摘要缺失 | 只按题名打分，`confidence` 降为 low/medium，`reason` 写明"仅题名" |
| 元数据冲突（年份/作者/卷期） | 按来源优先级取值，冲突值全部留在 `evidence.json`，不静默丢弃 |
| 标注标准互相冲突 | 两条都保留，标 `review`，在 `arbitration.csv` 写明冲突字段 |
| 候选集为空 | 正常退出，`result.json` 给 `status=empty` 与原因，不报错、不编造 |

## 输出（/app/output）

| 文件 | 内容 |
|---|---|
| `result.json` | 主交付：按 rank 排序的记录、分数、标签、证据角色、confidence、理由、review_window、output_contract、case_id |
| `screening.csv` | 逐条：rank、merged_id、year、n_sources、score、概念覆盖、命中概念数、decision、角色、confidence、原因码、命中概念、题名 |
| `screening.json` | 概念组、打分口径、阈值、计数、角色分布 |
| `evidence.json` | 每条记录的 库→查询→原始响应 回溯链与字段级来源 |
| `coverage.json` | 缺口：失败库、缺失字段、单源记录、重复簇 |
| `arbitration.csv` | 灰区与冲突，待人工裁决 |
| `comparison.md` | 同一批候选集上"直拼+最粗去重"与"本 Skill"的指标差，现场计算 |
| `rubric_map.json` | 评分维度 → 证据文件 |
| `validation.json` | 自检 12 项（含 rank 连续升序、标签计数守恒、来源可追溯） |

## 逐条理由长什么样

```json
{"rank": 1, "merged_id": "m-0007", "score": 0.71, "decision": "include",
 "tier": "core", "confidence": "high",
 "matched_terms": ["gut", "microbiota", "infant", "cohort"],
 "reason": "题名/摘要命中研究问题实词；原始研究，直接相关"}
```

理由只写三类事实：命中了哪些实词、命中了哪条纳排条件、信息是否完整。不写"看起来相关"这类不可复核的话。

## 自检与异常

`validation.json` 覆盖：rank 从 1 连续升序、标签计数之和等于记录数、每条有来源、每条有理由、分数在 [0,1]、重复簇无跨簇共享 DOI、输出契约字段齐全等。任何一项失败即 `passed=false`，按 detail 修。

异常一律显式：案例缺字段、响应文件读不到、库失败、候选集为空，都写进 `coverage.json` 的 `gaps[]`，退出码仍为 0，不中断批处理。

## 边界

- 相关性基于题名/摘要词面覆盖，不读全文；摘要缺失时偏保守。
- 参考集为空时只给相对排序，不给绝对相关性，报告注明该假设。
- 灰区不自动合并；正式系统综述的纳排仍需双人独立标注。
- 不做全文阅读、不替代数据库接入、不写综述正文。
