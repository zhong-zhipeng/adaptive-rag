# 技术文档

生产向手册。结构参考 [Diátaxis](https://diataxis.fr/)：先能跑，再讲概念，再查参考，最后看上线。

**原则：只写仓库里真实存在的行为。** 评测集与运行方式见 [10 · 评测](10-evaluation.md) 和 [`eval/MEASURED.md`](../eval/MEASURED.md)。

## 文档约定

每一章的**重点机制**固定三块，避免「只讲概念不给代码」：

| 块 | 作用 |
|---|---|
| **要点** | 先给结论，便于快速理解 |
| **代码摘要** | 仓库里的真实片段（带文件路径），不是伪代码 |
| **为什么** | 取舍：为什么这样、不那样会怎样 |

完整实现以源文件为准；摘要只截关键分支，避免把整文件贴进文档。

## 怎么读

| 你想… | 去 | 关键代码 |
|---|---|---|
| 5 分钟跑通 | [02](02-getting-started.md) | `app/asgi.py`、`app/services/seed.py` |
| 分层与 Graph | [03](03-architecture.md) | `app/agents/graph.py`、`app/core/request_scope.py` |
| Adaptive-RAG / RRF / Self-RAG | [04](04-adaptive-rag.md) | `app/retrieval/` |
| 解析 / 切块 / 向量库 / Hybrid / 精排 | [15](15-ingest-and-retrieval.md) | `app/retrieval/`、`app/providers/embeddings.py` |
| 意图 / Skill / 工具 / HITL / MCP | [05](05-agents-and-tools.md) | `app/agents/nodes/`、`app/tools/`、`app/mcp/` |
| HTTP / SSE | [06](06-api-reference.md) | `app/api/routes/chat.py`、`app/schemas/chat.py` |
| 环境变量 | [07](07-configuration.md) | `app/config/settings.py` |
| 超时重试 / 指标 | [08](08-reliability.md) | `app/core/retry.py`、`app/observability/` |
| 注入 / 越权 / 密钥 | [09](09-security.md) | `app/guardrails/`、`app/tools/permissions.py` |
| 评测与回归 | [10](10-evaluation.md) | `eval/runner.py` |
| 评测数据与运行说明 | [14](14-evaluation-report.md) | `eval/MEASURED.md`、`eval/dataset/` |
| Docker | [11](11-deployment.md) | `docker-compose.yml` |
| 架构图与运行流程 | [17-architecture-flow](17-architecture-flow.md) | 启动 → 检索 → 生成 → 观测 |
| 策略对照实验 | [21-strategy-comparison](21-strategy-comparison.md) | `eval/strategy_comparison.py` |

## 章节

1. [产品与问题定义](01-overview.md)
2. [快速开始](02-getting-started.md)
3. [系统架构](03-architecture.md)
4. [Adaptive-RAG 与检索](04-adaptive-rag.md)
5. [智能体、工具与 HITL](05-agents-and-tools.md)
6. [API 参考](06-api-reference.md)
7. [配置参考](07-configuration.md)
8. [可靠性与可观测性](08-reliability.md)
9. [安全与护栏](09-security.md)
10. [评测与回归](10-evaluation.md)
11. [部署与运维](11-deployment.md)
12. [限制与路线图](12-limitations.md)
14. [评测数据与运行说明](14-evaluation-report.md)（数据集、字段、运行命令）
15. [解析、切块、向量化与检索](15-ingest-and-retrieval.md)
17. [政策问答检查点与恢复](17-policy-checkpoint-recovery.md)（独立 API、进程重启实验与实现边界）
18. [模型调用账本](18-llm-accounting-ledger.md)（逻辑调用、实际尝试、未知用量与恢复计量）
19. [会话上下文与追问](19-conversation-memory.md)
20. [原生 Function Calling](20-native-function-calling.md)
21. [固定策略与自适应策略对照](21-strategy-comparison.md)

## 仓库地图

```text
app/
  api/            HTTP：路由、校验、SSE
  services/       ChatService、DI 容器、种子数据
  agents/         LangGraph 状态机与节点
  retrieval/      解析、清洗、切分、BM25、向量、RRF、Adaptive、Self-RAG
  tools/          15 业务工具 + Registry + 权限
  mcp/            本地/远程 MCP，统一成 Tool
  skills/         退货/跟踪/推荐 JSON，按需加载
  repositories/   订单、会话、幂等
  providers/      DeepSeek / Embedding / Cross-Encoder
  guardrails/     注入、边界、忠实度
  memory/         128k 预算与三级压缩
  prompts/        版本化模板
  observability/  JSON 日志、Prometheus、contextvars
knowledge/        政策文档（Markdown；生产还可 PDF/Office/HTML/图片）
eval/             离线集 + runner
tests/            unit / integration / e2e
desktop/          Electron 桌面端（构建脚本与补丁）
docs/             本手册
```

请求路径（记住这一条就能画架构图）：

```text
HTTP → ChatService → LangGraph → Retriever 或 Tool → Provider / DB
```
