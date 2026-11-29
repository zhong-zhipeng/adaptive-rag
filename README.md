# Adaptive RAG

<p align="center">
  <img alt="CI" src="https://github.com/zhong-zhipeng/adaptive-rag/actions/workflows/ci.yml/badge.svg">
  <img alt="Python 3.11+" src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/API-FastAPI-009688?logo=fastapi&logoColor=white">
  <img alt="React and TypeScript" src="https://img.shields.io/badge/Web-React%20%2B%20TypeScript-149eca?logo=react&logoColor=white">
  <img alt="License: MIT" src="https://img.shields.io/badge/License-MIT-yellow.svg">
</p>

基于 FastAPI、LangGraph 与 React + TypeScript 的电商客服问答工作台：支持按问题复杂度路由、混合检索与精排、受权限约束的工具调用与人工确认，以及流式 Web 对话界面。

![Adaptive RAG Web 工作台](docs/assets/frontend-snapshot.png)

## 快速开始

在 macOS 打开「终端」、Windows 打开 PowerShell 后依次执行：

```bash
git clone https://github.com/zhong-zhipeng/adaptive-rag.git
cd adaptive-rag
```

### Docker

安装 Docker Desktop 后，在仓库根目录执行：

```bash
docker compose up --build -d
```

启动后浏览器打开 `http://127.0.0.1:8000`，健康检查在 `/api/v1/health`，API 文档在 `/docs`。

### 本地运行（一条命令自动打开浏览器）

需要 Python 3.11+；构建前端工作台另需 Node.js 与 npm。

**macOS / Linux**

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
cd frontend && npm ci && npm run build && cd ..
python -m app.run
```

**Windows PowerShell**

```powershell
py -3.11 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
Copy-Item .env.example .env
cd frontend; npm ci; npm run build; cd ..
python -m app.run
```

`python -m app.run` 启动就绪后会自动在浏览器打开 `http://127.0.0.1:8002`；无桌面环境可加 `--no-browser`，指定端口可加 `--port`。之后再次运行只需激活虚拟环境并执行 `python -m app.run`。

前端开发热更新模式（另开两个终端）：

```bash
uvicorn app.asgi:app --reload --port 8002
```

```bash
cd frontend
npm run dev
```

开发模式浏览器访问 `http://127.0.0.1:5173`（Vite 会将 `/api` 代理到 `http://127.0.0.1:8002`）。也可在根目录运行 `python -m app.cli` 进入终端对话。

## 配置示例

复制 `.env.example` 为 `.env` 后按需填写。默认留空 `DEEPSEEK_API_KEY` 即可进入离线证据回答模式：

```dotenv
APP_ENV=development
KNOWLEDGE_DIR=knowledge

# LLM（留空时走离线模式）
DEEPSEEK_API_KEY=
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-chat

# 本地持久化（Docker Compose 会覆盖为 PostgreSQL / Redis / Qdrant）
DATABASE_URL=sqlite+aiosqlite:///./data/local/app.db
REDIS_URL=
QDRANT_URL=
```

不要将 `.env` 或真实密钥提交到仓库。更多可选部署配置见 [docker-compose.single.yml](docker-compose.single.yml) 与 [docker-compose.multi.yml](docker-compose.multi.yml)。

## 功能使用

- **流式对话**：在输入框输入问题按 `Enter` 发送，`Shift + Enter` 换行，支持生成途中停止和失败后重试。
- **来源引用与文档分栏**：回答附带来源引用胶囊，点击后在右侧分栏打开对应政策原文并定位到相关章节；也可从侧栏左下角「知识库」浏览和筛选全部文档。
- **执行过程与完整报告**：点击回答下方的「执行过程」在右侧查看分步明细，并可一键在新标签页展开完整报告（含向量分布图）。
- **人工确认卡片**：涉及写操作的工具调用会先展示确认卡片与参数明细，确认后才会执行。
- **模型配置**：首次未配置密钥时会提示填写 API Key（也可点击「跳过，使用离线模式」）；后续可在侧栏左下角「模型设置」修改，配置仅保存在项目根目录 `.env` 中并即时生效。
- **会话搜索与外观**：点击侧栏「搜索对话」或按 `⌘K` / `Ctrl+K` 搜索本地会话，删除提供页内二次确认；顶栏支持全屏与浅色/深色主题切换。

API 快速调用示例：

**macOS / Linux**

```bash
curl -s http://127.0.0.1:8002/api/v1/chat \
  -H 'content-type: application/json' \
  -d '{"message":"定制商品过了七天，但有质量问题还能退吗？","user_id":"u_demo"}'
```

**Windows PowerShell**

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8002/api/v1/chat `
  -ContentType "application/json" `
  -Body '{"message":"定制商品过了七天，但有质量问题还能退吗？","user_id":"u_demo"}'
```

## 目录职责

| 路径 | 职责 |
|---|---|
| `app/api/` | FastAPI 路由、SSE 流式接口、管理面板与报告页 |
| `app/services/` | 对话编排服务、依赖容器与演示数据初始化 |
| `app/agents/` | LangGraph 状态机、意图识别、复杂度路由与忠实度检查 |
| `app/retrieval/` | 文档解析、切块、BM25 与向量混合检索、精排与自纠错 |
| `app/tools/` | 业务工具注册、参数校验与权限控制 |
| `app/providers/` | 生成模型、Embedding 与 Rerank 适配器 |
| `app/repositories/` | 订单、会话与幂等存储 |
| `app/observability/` | 结构化日志、追踪上下文与指标 |
| `frontend/` | React + TypeScript + Vite Web 工作台 |
| `knowledge/` | 知识库政策文档 |
| `eval/` | 离线评测脚本与数据集 |
| `tests/` | 单元、集成与端到端测试 |
| `docs/` | 设计、接口与部署文档 |

## 验证命令

在仓库根目录执行后端检查（与 CI 一致）：

```bash
python -m ruff format --check .
python -m ruff check .
python -m mypy
python -m pytest -q
```

在 `frontend/` 下执行前端测试与构建：

```bash
cd frontend
npm test
npm run build
```

## 许可

MIT，见 [LICENSE](LICENSE)。
