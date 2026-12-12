# 输出契约：result.json 怎么长出来的

## 原则

案例给的 `output_contract` 是**唯一优先**。它有就让位，没有才用默认。任何字段都不能靠猜。

## 契约探测顺序

`case.json` 里依次找：`output_contract` → `contract` → `output_schema` → `output` → `expected_output`。
找到后：
1. 扫 JSON 文本，命中 `results / candidates / records / papers / items / findings / literature / hits / retrieved / documents` 之一 → 作为记录容器名；否则用 `results`。
2. 扫字段别名（`title/题名`、`authors/作者`、`year/年份`、`journal/期刊`、`doi`、`abstract/摘要`、`type/类型`、`url`），命中的进记录字段列表，并强制加 `status` 与 `evidence_ref`。
3. 契约里的其他顶层键，若本 Skill 无数据来源，填 `null` 并在 `contract_notes` 写"无对应数据来源，置 null（未臆造）"。

## 默认契约（案例没给时）

```json
{
  "case_id": "…",
  "status": "complete|partial",
  "summary": {"n_records": 0, "n_sources_ok": 0, "provenance_completeness": 1.0, "…": "…"},
  "sources": [{"source": "crossref", "coverage": "full", "records_returned": 2}],
  "field_coverage": {"title": {"present": 10, "unknown": 0, "absent": 0, "coverage_rate": 1.0}},
  "gaps": [{"gap_id": "G-SRC-pubmed", "type": "source_unavailable", "severity": "high"}],
  "reference_comparison": {"available": false},
  "results": [
    {"title": "…", "authors": ["Zhang, Wei"], "year": 2020, "journal": "Physical Review A",
     "doi": "10.1103/PhysRevA.101.012345", "type": "journal-article",
     "status": "complete", "evidence_ref": "fed:8bda32a96604",
     "_field_status": {"title": "present", "volume": "absent"},
     "_missing_fields": ["volume"], "_conflicts": 2}
  ],
  "artifacts": {"evidence": "evidence.json", "coverage": "coverage.json"}
}
```

## 每条记录的必备语义

| 字段 | 含义 | 不许出现的情况 |
|---|---|---|
| `status` | `complete` = 题名/年份/身份依据/title 作者齐全；`partial` = 缺核心字段 | 缺核心字段却写 complete |
| `evidence_ref` | 合并 ID，可在 `evidence.json` 里查到来源链 | 指向不存在的 ID |
| `_field_status` | 每个字段的三态 | 丢掉 absent 信息 |
| `_missing_fields` | 缺失字段清单 | 把 unknown 混进 missing |

## 顶层 `status` 的判定

- 有任何 `severity=high` 的缺口 → `partial`；
- 全部来源 full 且无高危缺口 → `complete`；
- 预算/时间耗尽 → `partial`，并附 `budget_exhausted` 缺口。

## 为什么保留 `_` 前缀字段

评分器只需要契约字段；复核者需要知道"这个字段为什么是空的"。`_` 前缀让两者共存而不污染契约。

## 附件文件

- `evidence.json`：一行一条记录，含 `chain`（来源、record_id、query_id、raw_ref）、`field_sources`、`raw_paths`、`conflicts`。
- `coverage.json`：来源矩阵、字段矩阵、缺口。
- `arbitration.csv`：灰区配对。
- `validation.json`：自检 12 项。

任何一份都可以独立打开、独立复算，不依赖模型再解释一遍。