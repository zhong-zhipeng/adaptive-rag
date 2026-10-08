# 评测数据集与复现

本仓库附带离线评测集与运行脚本。`eval/runner.py` 负责加载数据、调用可替换的生成/检索后端，并把原始结果写到 `eval/reports/`。报告文件按 `.gitignore` 忽略，不随仓库分发。

## 数据集

| 文件 | 用途 | 规模 |
|---|---|---|
| `eval/dataset/intent_280.jsonl` | 14 类意图金标 | 280 行（14 类 × 20 条） |
| `eval/dataset/rag_eval.jsonl` | 政策检索 / 生成金标 | 215 行 |
| `eval/dataset/e2e_eval.jsonl` | 端到端路径覆盖 | 16 行 |

`rag_eval.jsonl` 按 `category` 分为 `single_hop` 120、`multi_hop` 55、`cross_clause` 25、`no_answer` 15。

知识库 `knowledge/` 有 100 篇 Markdown；`app/static/vector_points.json` 保存 465 个点的二维投影，用于前端可视化，不参与评测。

## 运行

```bash
python -m eval.runner --task all --llm
python -m eval.runner --task intent --llm
python -m eval.runner --task retrieval
python -m eval.runner --task generation --llm
python -m eval.runner --task e2e --llm
```

带 `--llm` 的任务需要配置 `DEEPSEEK_API_KEY`；不带 `--llm` 时使用离线路径。首次启用本地 Embedding / Cross-Encoder 时可能需要下载权重，国内可设置 `HF_ENDPOINT=https://hf-mirror.com`。

## 报告

原始结果写入 `eval/reports/*.json`，字段以 `eval/runner.py` 为准。修改 Prompt、切分策略或知识库后，应重新运行对应任务并生成新的报告文件。
