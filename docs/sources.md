# 库清单与配置（7 个来源）

本表是 `scripts/adapters.py` 里实际实现的查询方式，不是通用介绍。字段映射见
`reference/field_mapping.csv`，各库的权威字段与降级路径见 `reference/source_matrix.md`。

| source | 查询语法 | 鉴权 | 速率/额度 | 典型返回 | 已知限制 |
|---|---|---|---|---|---|
| `openalex` | `search=` 全文检索，`per-page` 分页 | 无（建议带 `mailto`） | 10 请求/秒 | JSON，`results[]`，含 `doi`/`cited_by_count`/`abstract_inverted_index` | 摘要为倒排索引，需还原 |
| `europepmc` | `query=` 支持 `TITLE:`/`AUTH:` 字段 | 无 | 未公开硬限，建议 <5 请求/秒 | JSON，`resultList.result[]` | 部分记录无 DOI，只有 PMID/PMCID |
| `arxiv` | `search_query=all:`，Atom 返回 | 无 | 建议 1 请求/3 秒 | Atom XML，`<entry>` | 只有预印本 ID，无 DOI；题名含 LaTeX |
| `crossref` | `query.bibliographic=` | 无（建议 `mailto`） | 公共池限速，易 429 | JSON，`message.items[]` | 本机网络下 TLS 握手常超时，已按 `network` 缺口处理 |
| `pubmed` | `esearch` + `esummary`/`efetch` | 无（>3 请求/秒需 API key） | 3 请求/秒 | XML | 需两步（先 ID 再摘要） |
| `datacite` | `query=` | 无 | 未公开 | JSON，`data[]` | 偏数据集/软件，非论文 |
| `semantic_scholar` | `paper/search?query=` | 可选 API key | 匿名共享池，常 429 | JSON，`data[]` | 429 时按 `rate_limited` 降级，不重试到底 |

## 失败语义

每个库的每次查询都返回统一结构：

```
status: ok | failed | skipped
error_class: ok | network | rate_limited | http_4xx | http_5xx | auth | parse | not_attempted
```

`failed` 与"检索结果为空"是两件事：前者进 `coverage.json` 的 `source_matrix` 并计为缺口，
后者只表示该查询没有命中。任何库失败都不会让流程中断，也不会被写成"没有文献"。

## 案例内响应优先

若 `/input/case.json` 提供了某库的原始响应（内联对象或文件路径），该库不发网络请求，
直接使用案例响应，并在 `source_status.json` 里记 `mode=case_fixture`。这保证离线可复现，
也保证评测环境无外网时结果不退化为空。

## 不覆盖

需要机构授权或 API Key 的库（Web of Science、Scopus、CNKI、万方）不在范围内；
`reference/source_matrix.md` 里明确列出，避免被误读为"已检索"。
