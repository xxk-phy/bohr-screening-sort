# 失败降级手册

原则：**失败要变成一句明确的话，而不是一个空的列表。**

## 错误分类与处置

| error_class | 含义 | 立即动作 | 对外表述 |
|---|---|---|---|
| `timeout` | 6 秒内无响应 | 重试 1 次（退避 1s）；仍失败→记录缺口 | "该库响应超时，未取得结果" |
| `rate_limited` (429) | 触发限流 | 退避 1s 后重试 1 次；仍 429→降级为缺口，不刷 | "该库限流，本轮只取到部分结果" |
| `auth` (401/403) | 需要 Key 或无权限 | 不重试，直接降级；换同字段的其他库 | "该库需授权，本轮未覆盖" |
| `http_4xx` | 请求非法 | 检查查询语法/参数，不重试 | "查询语句被该库拒绝，需改写" |
| `http_5xx` | 服务端错误 | 重试 1 次 | "该库服务异常" |
| `parse_error` | 返回格式变了 | 记录原始片段，降级 | "响应格式与预期不符，已跳过解析" |
| `encoding_error` | 编码异常 | 用 UTF-8 replace 兜底并标注 | "该记录存在编码异常，字段可能不完整" |
| `network` | 无网络/DNS 失败 | 不重试；整体转离线模式 | "运行环境无外网，仅使用案例提供的响应" |

## 四种必须显式说明的边界

1. **空结果 ≠ 失败**：HTTP 200 且 `total=0` 是"查了没有"，写 `status=ok, records=0`；请求异常才是 `failed`。
2. **未尝试 ≠ 没有**：`--offline` 且案例没有该库响应 → `not_attempted`，在结论里单列，不能说"该库无相关文献"。
3. **字段缺失 ≠ 值为空**：`absent` 与 `unknown` 分开计数（见 `merge_priority.md`）。
4. **单源 ≠ 可信**：只有 1 个来源的记录单独列出，供人工决定是否采信。

## 案例缺 case.json（只给了 task.md 和一堆原始响应文件）

1. `ls -R /input` 先看清实际有哪些文件，不要凭题面猜文件名。
2. 手工拼一个最小 case.json，字段够用即可：

```json
{
  "case_id": "取自 task.md 或目录名",
  "research_question": "从 task.md 抄一句原话",
  "sources": ["crossref", "europepmc"],
  "source_responses": {
    "crossref": "/input/crossref_response.json",
    "europepmc": "/input/europepmc_response.json"
  },
  "output_contract": {}
}
```

3. `source_responses` 的值可以是**文件路径字符串**，`adapters` 会自己读文件；不确定某个库有没有响应，就不要写进 `sources`，让它出现在 `not_attempted` 里，比编一个空响应诚实。
4. `output_contract` 留空就走默认契约；`result.json` 会把契约里没有的字段置 null 并写 `contract_notes`。
5. 拼完再跑 `all`，`introspect` 会回显它读到的来源清单，先核对一遍再往下走。

## 部分交付

当预算/时间耗尽（例如 64 次模型请求或 900 秒上限）：
- 已完成的部分照样写进 `result.json`，`status` 写 `partial`；
- 在 `gaps` 里加一条 `budget_exhausted`，写清"已完成 X/Y 个库、Z 条记录"；
- 不删除已生成的中间产物，便于复核者继续。

## 不许做的事

- 用模型记忆补全没取到的元数据；
- 把失败来源从 `sources[]` 里删掉，让结果看起来"全绿"；
- 把 `not_attempted` 写成 `ok, 0 records`；
- 在摘要里说"已全面检索"而实际只覆盖了 2 个库。