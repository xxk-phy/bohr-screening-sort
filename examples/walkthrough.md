# 走查：一个案例从输入到结果

## 1. 输入

`examples/case_min.json` 里放了三个来源的响应：

- Crossref：2 条（一篇 Phys. Rev. A 论文、一篇 Quantum 论文）
- Europe PMC：3 条（同一篇 Phys. Rev. A 的镜像、一条 2018 年的同名预印本、一条撤稿声明）
- OpenAlex：1 条（还是那篇 Phys. Rev. A）
- `sources` 里声明了 PubMed，但没给响应 → 用来演示"未尝试 ≠ 没有"

## 2. 运行

```bash
python3 scripts/fs_cli.py all --case examples/case_min.json --work /tmp/work --out /tmp/out --offline
```

## 3. 中间产物

`/tmp/work/normalized.json`：6 条 canonical 记录。可以直接看到跨库差异：

- Crossref 的 DOI 是 `10.1103/PhysRevA.101.012345`，Europe PMC 给的是小写；
- Europe PMC 的作者串是 `"Zhang W, Li Q."`，被拆成两个人（`Zhang, W.` / `Li, Q.`），而不是拼成一个人；
- Europe PMC 的题名带 `<i>` 标签和结尾句点，归一后与 Crossref 一致。

`/tmp/work/clusters_raw.json`：4 个簇。

- 簇 1（3 个成员，identifier_match）：DOI 相同，Crossref + Europe PMC + OpenAlex；
- 簇 2、3、4 都是单例。

`/tmp/work/clusters_raw.json` 的 `arbitration`：2 条灰区配对。

- Crossref 的 2020 论文 vs Europe PMC 的 2018 同名记录：`title_similarity=1.0`，但 `year_delta=2`，不自动合并；
- Europe PMC 的两条之间同样处理。

## 4. 输出

`/tmp/out/result.json`：

- `summary.n_records=4`，`n_multi_source=1`，`n_single_source=3`；
- `sources` 里 PubMed 是 `not_attempted`，`gaps` 里有 `G-SRC-pubmed`（high）；
- 撤稿声明触发 `G-RETRACT`（high），因此顶层 `status=partial`；
- 每条记录带 `_field_status`，例如卷期页在 OpenAlex 是 `absent`、在 Crossref 是 `present`。

`/tmp/out/evidence.json`：第一行就是那篇三库论文的完整链条：

```json
{"merged_id":"fed:8bda32a96604","identity_basis":["doi=10.1103/PhysRevA.101.012345"],
 "chain":[{"source":"crossref","record_id":"crossref:doi:…","query_id":"crossref-q1","raw_ref":"raw/crossref-q1.json#0"},
          {"source":"europepmc","…":"…"},{"source":"openalex","…":"…"}],
 "field_sources":{"doi":"crossref","pmid":"europepmc","abstract":"europepmc","journal":"crossref"}}
```

`/tmp/out/arbitration.csv`：两行，`reason` 写着"年份相差 2 年"。

`/tmp/out/validation.json`：12 项检查，`passed=true`。

## 5. 换一份案例要看什么

- 案例里没有 `source_responses` 时，`search` 会尝试真实请求；无外网就 `--offline`，未尝试的库会明确列出来。
- 案例的 `output_contract` 字段名与默认不同（例如 `candidates` + `ccf_rank`）时，`emit` 会按契约改容器名与字段，识别不了的字段填 `null` 并写进 `contract_notes`。
- 参考集给了 DOI 列表时，`coverage.json.reference_comparison` 会算命中率并逐条列未命中。