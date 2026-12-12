# bohr-fedsearch · 使用说明

多数据库联合检索 Skill。把 7 个学术库的结果归并成一份不重复、字段可追溯、缺口明示的记录集，并按研究问题做相关性排序。

## 评审 60 秒路径

1. `SKILL.md` — 交付什么、何时用、硬性约束；
2. `SUBMISSION.md` — 为什么值得做、关键做法、示例上的实测数字；
3. `bench/report.md` — 五个真实三库快照案例的回归结果（含基线对照）；
4. `examples/walkthrough.md` — 一步步看中间产物长什么样。

## 环境要求

- Python 3.9+（只用标准库，无第三方依赖）
- 无需 API Key；有外网时用匿名额度，无外网时用案例自带响应
- 磁盘：每次运行产物 < 5MB

## 安装

把本目录整体放到 Skill 目录即可（例如 `/skills/weekly-skill/`），保证 `SKILL.md` 在该目录根部。

```bash
ls /skills/weekly-skill/SKILL.md     # 确认存在
```

## 一次完整调用

```bash
python3 scripts/fs_cli.py all \
  --case /input/case.json \
  --work /app/work \
  --out  /app/output \
  --offline            # 沙箱内建议加；有外网可去掉
```

产物在 `/app/output`：

```
result.json      主交付（按案例 output_contract 自适应，记录按相关性排序）
evidence.json   每条记录的来源链
coverage.json    来源矩阵 / 字段矩阵 / 缺口
screening.csv    相关性分数 + 纳入/待核/排除判定 + 命中词
comparison.md    同一批输入上"直拼做法 vs 本 Skill"的指标对照
arbitration.csv  灰区配对（未自动合并）
rubric_map.json  评分维度 → 文件/字段索引
validation.json  自检 12 项（C0–C11）
```

## 输入格式

`case.json` 至少要有研究问题与来源之一：

```json
{
  "case_id": "case-001",
  "research_question": "quantum Fisher information in non-Markovian systems",
  "sources": ["crossref", "europepmc", "openalex"],
  "output_contract": {"results": ["title", "authors", "year", "journal", "doi"]},
  "reference_set": ["10.1103/PhysRevA.101.012345"],
  "source_responses": {"crossref": {...}, "europepmc": {...}}
}
```

`source_responses` 也可以叫 `responses` / `fixtures` / `search_results` / `results_by_source`，键名直接用库名。

## 常用参数

| 参数 | 作用 |
|---|---|
| `--offline` | 只读案例内响应，不发网络请求 |
| `--sources crossref,europepmc` | 覆盖案例声明的来源清单 |
| `--limit 20` | 每库返回条数上限 |
| `--timeout 6` | 单请求超时秒数 |

## 常见问题

**Q：validation 里 C5 失败（DOI 无法回溯）**
说明结果里出现了原始响应中没有的 DOI。检查是否手工改过 `merged.json`，或案例响应被裁剪。重跑 `all` 即可。

**Q：某个库一直是 not_attempted**
离线模式且案例没给该库响应。这是"未尝试"，不是"没有结果"，会作为 `source_unavailable` 缺口出现在 `result.json` 里。

**Q：结果条数比预期少**
先看 `arbitration.csv`：灰区配对不会自动合并，可能有两篇被判定为待人工确认。再看 `gaps` 里是否有 `single_source_records`。

**Q：想只跑某一步**
用分步命令（见 `SKILL.md`），每步都会把中间产物写到 `--work` 目录。

## 版本与维护

- 版本：1.0（2026-12）
- 变更记录：`CHANGELOG.md`
- 兼容：Python 3.9 / 3.10 / 3.11 / 3.12 / 3.13 均已本地验证
- 适用范围：期刊论文、会议论文、预印本、数据集元数据；不含全文获取与正文抽取