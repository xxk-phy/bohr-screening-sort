# 合并规则：字段优先级与冲突消解

## 优先级（同一字段谁的写法算数）

| 字段 | 优先级（左高右低） | 理由 |
|---|---|---|
| doi | Crossref > DataCite > OpenAlex > S2 > Europe PMC > PubMed > arXiv | Crossref 是 DOI 注册机构，最接近权威登记 |
| pmid / pmcid | PubMed > Europe PMC > S2 | NLM 是 PMID 的分配方 |
| arxiv_id | arXiv > S2 > OpenAlex | arXiv 原生 |
| title | Crossref > PubMed > Europe PMC > OpenAlex > DataCite > arXiv > S2 | 出版商提交的题名最完整（含副标题） |
| authors | Crossref > PubMed > Europe PMC > OpenAlex > DataCite > arXiv > S2 | 结构化作者列表优于字符串 |
| year | Crossref > PubMed > Europe PMC > OpenAlex > DataCite > arXiv > S2 | 正式出版年优先于预印本年 |
| journal | Crossref > PubMed > Europe PMC > OpenAlex > S2 | 刊名以出版商登记为准 |
| volume/issue/pages | Crossref > PubMed > Europe PMC > OpenAlex | 卷期页只有书目库可靠 |
| abstract | Europe PMC > PubMed > Crossref > OpenAlex > arXiv > S2 | 生医全文库摘要最完整；arXiv 摘要常为预印本版 |
| type | Crossref > PubMed > OpenAlex > DataCite > arXiv > S2 | 文献类型影响后续筛选 |
| url | Crossref > OpenAlex > arXiv > Europe PMC > DataCite > S2 | 优先 DOI 解析地址 |

同级来源之间按 `record_id` 字典序取，保证稳定。

## 冲突消解

1. 先把同字段的候选值按优先级排序，取第一个 `present` 值。
2. 判断其余候选是否"等价"：
   - `year` 允许 ±1（在线优先与纸本年份差异）；
   - `title` 相似度 ≥ 0.97 视为等价（句点、大小写、标签差异不算冲突）；
   - `authors` 前三位归一化姓名一致视为等价；
   - `abstract` 前 200 字一致视为等价；
   - 其他字段去空白小写后全等才算等价。
3. 不等价 → 写 `conflicts[]`：
```json
{"field":"journal","chosen":{"value":"Physical Review A","source":"crossref"},
 "rule":"按 SOURCE_RANK[journal] 取最高优先级；同级按 record_id 字典序",
 "candidates":[{"source":"crossref","value":"Physical Review A"},
               {"source":"europepmc","value":"Physical review. A"}],
 "resolved":true}
```
4. 冲突**不丢信息**：所有候选值都保留，复核者能看到被舍弃的写法。

## 缺失与未知

- `absent`：该库这条记录没有这个字段。合并后若所有来源都 absent，写进 `missing_fields`，并注明"所有来源均未返回该字段"。
- `unknown`：字段在，但值空/非法/解析失败。写进 `unknown_fields`，理由写"字段存在但无可用值"。
- 两者在 `field_matrix` 中分别计数，覆盖率只按 `present` 计算。

## 不允许的操作

- 不从标题/摘要里推断 DOI、年份、作者；
- 不把 `unknown` 填成空字符串当作"没有"；
- 不对摘要做改写或摘要式压缩后当作原始摘要；
- 不因为某字段冲突就丢弃整条记录。