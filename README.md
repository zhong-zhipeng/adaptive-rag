# Adaptive RAG

<p align="center">
  <img alt="Python 3.11+" src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/API-FastAPI-009688?logo=fastapi&logoColor=white">
  <img alt="React and TypeScript" src="https://img.shields.io/badge/Web-React%20%2B%20TypeScript-149eca?logo=react&logoColor=white">
  <img alt="License: MIT" src="https://img.shields.io/badge/License-MIT-yellow.svg">
  <img alt="CI" src="https://github.com/zhong-zhipeng/adaptive-rag/actions/workflows/ci.yml/badge.svg">
</p>

Adaptive RAG 是一个面向电商客服的问答与工作流系统：按问题复杂度分流，走混合检索、多跳自纠错或受权限约束的业务工具，并用 FastAPI 提供 API、流式对话与 Web 工作台；附带 macOS 桌面端。

## 为什么做这个

| 维度 | 简单 RAG | Adaptive RAG |
|---|---|---|
| 路由 | 所有问题都走向量检索 | 按复杂度五路分流，问候不检索，越权直接拒答 |
| 召回 | 单路向量 top-k | BM25 + 稠密向量 + RRF 融合 + Cross-Encoder 精排 |
| 写操作 | 模型直接调用工具 | 参数校验、权限、待确认、幂等与审计 |
| 依赖故障 | 任一依赖不可用即失败 | 分层降级，`/capabilities` 报告实际后端 |
| 工程化 | 本地脚本跑通即完成 | 双版本 CI、三档部署、健康检查与指标 |

## 界面

Web 工作台支持流式显示、来源引用、本地会话搜索、深色模式与确认卡片。下图是一次带多条政策来源引用的退货提问。

![Adaptive RAG Web 工作台](docs/assets/frontend-snapshot.webp)

## 核心能力

| 能力 | 说明 | 代码入口 |
|---|---|---|
| 复杂度路由 | 按问题分流到 DIRECT / SINGLE / MULTI / AGENT / REFUSE，回答带 `strategy` | [`app/agents/graph.py`](app/agents/graph.py) · [`app/retrieval/adaptive.py`](app/retrieval/adaptive.py) |
| 混合检索与精排 | BM25、稠密向量、RRF 融合与 Cross-Encoder 精排，回答带 `citations` | [`app/retrieval/hybrid.py`](app/retrieval/hybrid.py) · [`app/retrieval/`](app/retrieval/) |
| 多跳与自纠错 | 查询改写、补检与忠实度检查，证据不足拒答 | [`app/retrieval/self_rag.py`](app/retrieval/self_rag.py) · [`app/agents/nodes/faithfulness.py`](app/agents/nodes/faithfulness.py) |
| 工具与人工确认 | 写操作先返回 `pending_action`，确认后才执行，保证幂等与审计 | [`app/tools/`](app/tools/) · [`app/agents/nodes/`](app/agents/nodes/) |
| 会话上下文 | 同 `session_id` 加载摘要与有界历史，补全追问省略表达 | [`app/services/chat_service.py`](app/services/chat_service.py) |
| 降级与可观测 | 分层降级，结构化日志、`trace_id` 与 Prometheus 指标 | [`app/services/container.py`](app/services/container.py) · [`app/observability/`](app/observability/) |
| Web 工作台 | React + TypeScript，流式、引用、会话搜索与确认卡片 | [`frontend/`](frontend/) |

## 运行链路

```mermaid
flowchart LR
    U["用户 · Web / CLI / HTTP"] --> API["FastAPI · JSON / SSE"]
    API --> S["ChatService"]
    S --> G["LangGraph：护栏 → 意图 → 复杂度路由"]
    G --> D["DIRECT"]
    G --> R["SINGLE / MULTI"]
    G --> A["AGENT"]
    G --> F["REFUSE"]
    R --> H["BM25 + 向量 → RRF → 精排"]
    A --> T["权限校验 → 工具 → 人工确认"]
    D --> O["生成 / 忠实度检查"]
    H --> O
    T --> O
    F --> O
    O --> X["回答 + 引用 + trace_id"]
```

对应代码：`app/asgi.py`、`app/services/chat_service.py`、`app/agents/graph.py`、`app/retrieval/`、`app/tools/`。完整节点与降级路径见[架构与运行流程](docs/17-architecture-flow.md)。

## 目录结构

```text
adaptive-rag/
├── app/                      # FastAPI 服务、LangGraph 与检索
│   ├── api/                  # HTTP 路由、校验、SSE
│   ├── services/             # ChatService、依赖容器、演示数据
│   ├── agents/               # LangGraph 状态机与节点
│   ├── retrieval/            # 解析、切块、混合检索、精排与自纠错
│   ├── tools/                # 业务工具、注册表与权限
│   ├── providers/            # 生成、Embedding 与 Rerank
│   ├── repositories/         # 订单、会话与幂等
│   └── observability/        # 日志、指标与请求上下文
├── frontend/                 # React + TypeScript Web 工作台
├── desktop/                  # Electron macOS 桌面端与构建脚本
├── knowledge/                # 政策文档
├── eval/                     # 离线评测集与 runner
├── tests/                    # 单元、集成与端到端测试
└── docs/                     # 技术文档
```

## 快速开始

### Docker

需要 Docker Desktop（WSL 2 后端）。在项目根目录执行：

```bash
# 默认演示：SQLite + BM25 + 内存缓存，无需外部密钥
docker compose up --build -d

# 单机：PostgreSQL + Redis
POSTGRES_PASSWORD=your-password docker compose -f docker-compose.single.yml up --build -d

# 多实例：PostgreSQL + Redis + Qdrant + 双 API + Nginx
POSTGRES_PASSWORD=your-password docker compose -f docker-compose.multi.yml up --build -d
```

启动后访问 `http://127.0.0.1:8000`，API 文档在 `/docs`，健康检查在 `/api/v1/health`。单机与多实例模式建议配置 `DEEPSEEK_API_KEY` 启用生成式回答；未配置时按离线证据回答，Redis、Qdrant、Embedding 或精排不可用时按降级策略继续运行。三档部署细节见[部署说明](docs/11-deployment.md)。

### 本地开发

需要 Python 3.11+；Web 开发另需 Node.js（见[前端 README](frontend/README.md)）。

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
uvicorn app.asgi:app --reload --port 8002
```

`.env` 中 `DEEPSEEK_API_KEY` 可留空进入离线演示模式；需要本地精排依赖可安装 `pip install -e ".[rerank]"`。不要提交 `.env` 或密钥。

发送第一条消息：

```bash
curl -s http://127.0.0.1:8002/api/v1/chat \
  -H 'content-type: application/json' \
  -d '{"message":"定制马克杯过了七天，但有质量问题还能退吗？","user_id":"u_demo"}'
```

响应包含 `answer`、`strategy`、`trace_id`，需要检索时带 `citations`。也可运行 `python -m app.cli` 进入终端对话，或用 `POST /api/v1/chat/stream` 走流式接口；完整字段见[API 参考](docs/06-api-reference.md)。

打开 Web 工作台：

```bash
cd frontend
npm ci
npm run dev
```

访问 `http://127.0.0.1:5173`，开发服务器会把 `/api` 代理到本地 FastAPI。前端会话列表存于浏览器本地，详见[前端 README](frontend/README.md)。

### macOS 桌面端

`desktop/` 提供 Electron 窗口版，启动时自动拉起本地 FastAPI（`127.0.0.1:8002`），关闭窗口即退出。构建需要 macOS arm64、Node.js 20+、Python 3.11+：

```bash
python3 -m venv desktop/runtime
./desktop/runtime/bin/pip install -e ".[rerank,docs]"
cd frontend && npm install && npm run build && cd ..
cd desktop/electron && npm install && cd ../..
./desktop/build.sh
```

运行时数据位于 `~/Library/Application Support/AdaptiveRAGDesktop/`，首次启动自动生成 `.env` 模板并导入演示知识库。

## 评测与回归

仓库附带离线评测集与运行脚本；数据集与复现命令见 [`eval/MEASURED.md`](eval/MEASURED.md) 和[评测说明](docs/14-evaluation-report.md)。

| 数据集 | 用途 | 规模 |
|---|---|---|
| `eval/dataset/intent_280.jsonl` | 14 类意图金标 | 280 行（每类 20 条） |
| `eval/dataset/rag_eval.jsonl` | 政策检索 / 生成金标 | 215 行（单跳 120 / 多跳 55 / 跨条款 25 / 无答案 15） |
| `eval/dataset/e2e_eval.jsonl` | 端到端路径覆盖 | 16 行 |

知识库 `knowledge/` 有 100 篇 Markdown；`app/static/vector_points.json` 保存 465 个点的二维投影，用于前端可视化。原始评测结果写入本地 `eval/reports/`，按 `.gitignore` 忽略，不随仓库分发。

CI 在 Python 3.11 / 3.12 上检查 Ruff、mypy、pytest 与前端构建：[查看工作流](.github/workflows/ci.yml)。本地可运行：

```bash
python -m pytest -q
python -m eval.runner --task retrieval
cd frontend && npm test && npm run build
```

## 边界

- API 尚未认证请求中的 `user_id`；前端默认 `u_demo` 仅供本地演示，部署前需由可信服务端认证并绑定身份。不应直接面向不可信用户开放。
- 订单与物流来自本地仓储演示数据，没有连接真实承运商或支付网关。
- Web 会话列表保存在浏览器 `localStorage`，清除站点数据或换设备后不会恢复。
- 知识库启动时全量 ingest，尚无增量删除接口；Embedding / 精排权重不可用时降级。

更多实现边界见[限制与路线图](docs/12-limitations.md)。

## 许可

MIT，见 [LICENSE](LICENSE)。
