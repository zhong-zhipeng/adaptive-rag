# 14 · 评测数据与运行说明

> 一句话：本章只说明评测集构成、数据字段和运行方式；结果由 `eval/runner.py` 生成到本地报告，不随仓库分发。

对应：[`eval/runner.py`](../eval/runner.py)、[`eval/metrics.py`](../eval/metrics.py)、[`eval/MEASURED.md`](../eval/MEASURED.md)。

## 数据集

| 文件 | 用途 | 条数 | 金标字段 |
|---|---|---|---|
| `eval/dataset/intent_280.jsonl` | 意图分类 | 280 | `intent`（14 类，每类 20 条） |
| `eval/dataset/rag_eval.jsonl` | 检索与生成 | 215 | `relevant_doc_ids`、`gold_answer_contains`、`category` |
| `eval/dataset/e2e_eval.jsonl` | 端到端路径 | 16 | `expect_refused`、`expect_keywords` |

`rag_eval.jsonl` 的类别分布：`single_hop` 120、`multi_hop` 55、`cross_clause` 25、`no_answer` 15。`e2e_eval.jsonl` 覆盖问候、政策、订单工具、拒答和转人工路径，演示用户为 `u_demo`，订单为 `ORD10001` / `ORD10002` / `ORD10003`。

知识库 `knowledge/` 有 100 篇 Markdown。文档级评测以文档 stem 为单位：`document_id` 去掉 `_{index}` 后与 `relevant_doc_ids` 比较。

## 运行

```bash
python -m eval.runner --task all --llm
python -m eval.runner --task intent --llm
python -m eval.runner --task retrieval
python -m eval.runner --task generation --llm
python -m eval.runner --task e2e --llm
```

带 `--llm` 的任务需要 `DEEPSEEK_API_KEY`；不带 `--llm` 的任务使用离线路径。首次启用本地 Embedding / Cross-Encoder 时可能需要下载权重。

## 报告

原始结果写入 `eval/reports/*.json`，按 `.gitignore` 忽略，不随仓库分发。报告字段以 `eval/runner.py` 为准。修改 Prompt、切分策略或知识库后，应重新运行对应任务并生成新的报告文件。

---

[返回目录](README.md)
