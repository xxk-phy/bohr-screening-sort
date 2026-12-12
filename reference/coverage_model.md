# 覆盖率与遗漏：口径、分类、报告

## 三个口径，别混着说

1. **来源覆盖**：计划查的库，有几个真正返回了可用结果（full / partial / failed / not_attempted）。
2. **字段覆盖**：合并后的记录里，每个关键字段有多少条 `present`，多少 `unknown`，多少 `absent`。
3. **参考文献覆盖**：案例若给了参考集，算命中率（recall），并对每条未命中做归因。

三者不能互相替代：库都查到了不等于字段齐；字段齐不等于参考集里的关键文献都找到。

## 来源矩阵

```
source | attempts | queries | coverage(full/partial/failed/not_attempted) | records_returned | error_classes
```
- `full`：所有查询成功且返回记录。
- `partial`：部分查询成功、部分失败。
- `failed`：全部失败。
- `not_attempted`：离线模式且案例未提供该库响应——这**不是**"该库没有相关文献"，必须单列。

## 字段矩阵

每个字段输出 `present / unknown / absent / coverage_rate / sources_supporting`。
`coverage_rate = present / 总记录数`。低于 60% 自动生成 `field_low_coverage` 缺口（摘要除外，摘要天然不全）。

## 缺口分类（每条都带 severity 与建议动作）

| 类型 | 触发 | 严重度 | 典型表述 |
|---|---|---|---|
| `source_unavailable` | 库失败/未尝试 | high | "Europe PMC 本轮未取得结果，该库覆盖为缺口，结论不得当作已覆盖" |
| `source_partial` | 部分查询失败 | medium | "PubMed 部分查询超时，返回 6 条，覆盖不完整" |
| `field_low_coverage` | 字段覆盖率 < 60% | medium/high | "doi 覆盖率 42%，其中 8 条来源未提供、3 条有空值" |
| `single_source_records` | 只在 1 个库出现 | low | "5 条记录只在一个库出现，未获第二来源交叉验证" |
| `field_conflict` | 跨库同字段值不等价 | low | "12 处字段冲突已按优先级消解，候选值全部保留" |
| `retracted_work` | 类型/摘要含撤稿标记 | high | "1 条记录为撤稿声明，引用前必须剔除" |
| `identifier_conflict` | 同 DOI 但标题/作者严重不一致 | high | 需人工核 |

## 参考集比对与漏检归因

案例给了 `reference_set` 时：
- 命中：DOI 全等（忽略大小写）优先，其次题名前 120 字符全等；
- 未命中：一律记 `not_retrieved`，归因写"未在任何已查询来源的返回中出现"，并给下一步动作（换题名/作者检索，或标注未覆盖）。
- **不估算"应该有多少篇"**：没有可信分母时，覆盖率只报"来源×字段"维度，不编造召回率。

## 报告范式（coverage.json → 人话）

> 计划 6 个库，4 个完整返回，1 个部分返回，1 个失败（PubMed 超时）。
> 合并后 37 篇唯一论文，其中 9 篇只在单一库出现。
> DOI 覆盖 89%，摘要覆盖 62%（Crossref 条目普遍无摘要）。
> 参考集 12 条命中 9 条，3 条未取回：2 条在未覆盖的 PubMed、1 条主题不匹配。
> 高危缺口 2 项，因此本次结果状态为 partial。

这段话里的每个数字都能在 `coverage.json` 里查到对应字段。