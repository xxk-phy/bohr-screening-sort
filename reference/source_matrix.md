# 库能力矩阵（本 Skill 实际支持的 7 个来源）

判断一个库值不值得查，不看它"有没有 API"，看它能不能给出**可核对的字段**和**稳定标识符**。下表是编排查询与判断缺口的依据。

| 库 | 稳定标识符 | 强项字段 | 弱项/常缺 | 检索语法要点 | 匿名额度与限制 | 典型失败模式 |
|---|---|---|---|---|---|---|
| Crossref | DOI（权威） | DOI、期刊名、卷期页、出版年、出版方、ISSN、文献类型 | 摘要常缺（尤其人文社科与出版商未开放）；作者名只有结构化时可靠 | `query.bibliographic` 做书目检索；`filter=from-pub-date:` 限年；`select=` 减字段 | 无需 Key；礼貌池建议加 UA 与少量请求 | 429 限流；`message.items` 为空但 HTTP 200（要判空而非判错） |
| Europe PMC | PMID、PMCID、DOI | 摘要、全文链接、引用关系、生命科学专有字段 | 非生医覆盖弱；`authorString` 是"姓+缩写"串，需二次拆 | `query=` 支持字段前缀（`TITLE:` `AUTH:` `SRC:MED`）；`resultType=core` 取摘要 | 无需 Key；`pageSize` ≤ 1000 | 返回 `hitCount` 有值但 `resultList.result` 为空（该页越界） |
| OpenAlex | OpenAlex ID、DOI | 跨学科大覆盖、作者机构消歧、引用计数、主题标签 | 元数据精度低于 Crossref（卷期页常缺）；摘要是倒排索引需还原 | `search=` 全文式检索；`select=` 减字段；`per-page` ≤ 200 | 无需 Key；建议 `mailto=` 进礼貌池 | 429；`abstract_inverted_index` 为 null（不是空摘要） |
| PubMed | PMID、PMCID、DOI | 生医权威、MeSH 主题词、出版类型 | 不含非生医；E-utilities 需两步（esearch→efetch） | `term=` 支持 `[tiab]` `[au]` `[dp]`；`retmax` 控条数 | 无需 Key，3 req/s；带 Key 10 req/s | esearch 返回 idlist 为空是"确实没有"，与请求失败要区分 |
| arXiv | arXiv ID、DOI（部分） | 预印本、版本时间、分类 | 无正式卷期页、无同行评审状态、部分条目无 DOI | `search_query=all:"…"`；返回 Atom XML 需解析 | 无需 Key；请求间隔建议 ≥3s | XML 解析失败；429；空 feed |
| DataCite | DOI（数据集/软件/预注册） | 非论文类科研产出、版本、关联 DOI | 无期刊卷期、作者结构不规范 | `query=`；`page[size]` | 无需 Key | 与论文库混检时类型污染（把数据集当论文） |
| Semantic Scholar | paperId、DOI、PMID、arXiv ID | 摘要、引用图、跨学科 | 限流最严；字段经常整块缺失 | `fields=` 必须显式列出；`limit` ≤ 100 | 无 Key 时很容易 429 | 429 长时间不退避；`data` 为 null |

## 编排原则

1. **DOI 以 Crossref 为准**，OpenAlex/S2 的 DOI 只用于匹配，不用于显示。
2. **摘要以 Europe PMC / PubMed 优先**（生医全文开放度高），Crossref 摘要作为补充。
3. **预印本与正式版分开取**：arXiv 只提供 arXiv ID 与版本时间，不与正式版强行合并。
4. **数据集不要混进论文集**：DataCite 结果按 `resourceTypeGeneral` 分流，标记 `is_dataset=true`。
5. **每个库至少记录一次尝试**，哪怕失败——"没查"和"查了没有"是两种结论。

## 缺口判定（与库能力绑定）

- 某库 `absent` 某字段且该库本就不提供 → `field_not_supported`（不算数据质量问题）。
- 某库提供该字段但本条为空 → `field_absent_in_record`（记录级缺口）。
- 请求失败/限流/鉴权 → `source_unavailable` / `source_rate_limited`，直接进高危缺口。
- 只有单库命中的记录 → `single_source_records`，提示"可能是该库独有，也可能是别库漏检"。