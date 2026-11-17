# 10 · 评测与回归

> 一句话：改 Prompt、切分或知识库后，用 `eval/runner.py` 重新跑对应任务；原始结果写到本地 `eval/reports/`，不随仓库分发。

## 本章目录

1. [命令与数据集](#命令与数据集)
2. [结果怎么产生](#结果怎么产生)
3. [CI](#ci)

对应：`eval/runner.py`、`eval/metrics.py`、`eval/dataset/`。

## 命令与数据集

```bash
python -m eval.runner --task all --llm
python -m eval.runner --task retrieval          # CI；装了 .[rerank] 且能加载权重时含 Cross-Encoder
python -m eval.runner --task intent --llm
python -m eval.runner --task generation --llm
python -m eval.runner --task e2e --llm
```

报告写入 `eval/reports/*.json`（git 忽略）。

| 文件 | 用途 | 条数 |
|---|---|---|
| `eval/dataset/intent_280.jsonl` | 14 类意图金标 | 280 |
| `eval/dataset/rag_eval.jsonl` | 政策检索 + 关键词 | 215 |
| `eval/dataset/e2e_eval.jsonl` | 注入 / 订单 / 政策路径 | 16 |

`rag_eval.jsonl` 的 `category` 分布：`single_hop` 120、`multi_hop` 55、`cross_clause` 25、`no_answer` 15。知识库 `knowledge/` 有 100 篇 Markdown。

## 结果怎么产生

检索评测以**文档**为单位：`document_id` 去掉 `_{index}` 得到文档 stem，再与金标 `relevant_doc_ids` 比较。意图、忠实度、关键词命中与延迟由 `eval/metrics.py` 中的函数计算，输出字段以 `eval/runner.py` 为准。

带 `--llm` 的任务调用真实模型，需要 `DEEPSEEK_API_KEY`；不带 `--llm` 的任务使用离线路径，便于 CI 重复运行。报告文件默认不入库，重新运行时会生成新的 JSON。

## CI

- PR：`pytest -q` + `python -m eval.runner --task retrieval`
- Prompt 变更：`--task intent --llm`，检查 `mismatches`
- 知识库变更：先更新 `rag_eval.jsonl` 的金标
- 装上 Cross-Encoder 后，报告里会出现 `hybrid+cross-encoder`

---

数据集与运行说明见 [`eval/MEASURED.md`](../eval/MEASURED.md) 和 [14](14-evaluation-report.md)。

上一章 [09](09-security.md) · 下一章 [11 · 部署](11-deployment.md)
