# 论文身份判定规则（去重）

## 为什么不能只用 DOI

- 预印本没有 DOI 或后来才有 DOI；
- 同一篇论文在 Crossref 与 OpenAlex 里 DOI 大小写、前缀写法不同；
- 数据集/软件有 DOI 但不是论文；
- 部分记录（撤稿声明、会议摘要、勘误）根本没有 DOI。

所以身份判定分三层，逐层放宽，且**每一层都留证据**。

## L1 标识符精确匹配（最高置信）

- 参与比对的键：`doi`（去前缀、去空白、小写）、`pmid`、`pmcid`、`arxiv_id`、`openalex_id`、`s2_id`。
- 任一键相同 → 判为同一实体，`match_kind=identifier_match`，证据写 `matched: doi=10.xxxx/yyy`。
- 冲突处理：DOI 相同但标题差异很大（相似度 < 0.6）→ 不直接合并，进仲裁，因为可能是 DOI 复用或元数据错误。

## L2 模糊匹配（自动）

打分：
- 标题相似度 `s = 0.55 × 序列相似度 + 0.45 × 词集合 Jaccard`，序列相似度用 `difflib.SequenceMatcher`；标题先做 NFKC、去变音符、去标点、去停用词。
- 年份差 `dy = |year_a − year_b|`，缺失记 99。
- 作者重叠 `ao = |交集| / min(|A|,|B|)`，作者名归一为"姓 名"小写无标点。

自动合并条件（同时满足）：
```
s ≥ 0.92  且  dy ≤ 1  且  (ao ≥ 0.34 或 ao == 0)
```
`ao == 0` 放行的原因：很多库只给第一作者或作者字段缺失，若要求作者必须重叠会把真重复判成两篇。此时在证据里标注 `author_overlap=0`，并在 `evidence.json` 里保留，供抽查。

## L3 仲裁区（不自动合并）

`s ∈ [0.82, 0.92)`，或 `s ≥ 0.92` 但 `dy > 1`，或 `0 < ao < 0.34` 的，一律写入 `arbitration.csv`：
```
left_record,right_record,title_similarity,author_overlap,year_delta,reason,left_title,right_title,left_doi,right_doi
```
`reason` 用人话写清为什么进灰区（例如"年份相差 2 年"、"作者重叠仅 0.17"）。

**为什么宁可留灰区也不硬合并**：错误合并会永久丢掉一篇论文，评审和用户都无法发现；留在仲裁表里最坏只是多一条待确认记录。

## 版本变体

同一论文的预印本与正式版：标题高度相似、年份差 0-2、作者重叠高，但一个带 `arxiv_id`、一个带期刊 DOI。
处理：**不合并**，在合并结果里给正式版标 `variant_of` 指向预印本（或反向），并保留各自来源。理由：两者引用价值不同（预印本可能已被替换），硬合并会让读者以为只有一条记录。

## 稳定性要求

- 聚类用并查集，边按 `(相似度降序, left_id, right_id)` 排序后依次合并，保证同一输入任意顺序都得到同一簇。
- 簇 ID 取簇内最小 `record_id`；合并 ID 取身份依据的 SHA1 前 12 位。
- 重复运行两次，`clusters.json` 与 `merged.json` 必须逐字节一致（除 run_meta 外）。