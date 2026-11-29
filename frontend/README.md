# Adaptive RAG Web 前端

基于 React、TypeScript 与 Vite 的对话工作台，支持流式回答、来源引用、右侧文档与 Trace 分栏、人工确认卡片、本地会话搜索与浅色/深色主题切换。

回答气泡仅展示最终可阅读内容与引用来源，不混入内部耗时或路由标签。

## 本地运行

需要 Node.js 与 npm。先在仓库根目录启动 FastAPI（`http://127.0.0.1:8002`），再新开一个终端执行：

```bash
cd frontend
npm ci
npm run dev
```

浏览器打开 `http://127.0.0.1:5173`。Vite 默认将 `/api` 代理到 `http://127.0.0.1:8002`，也可通过 `VITE_API_BASE` 指定其他后端地址。

上述命令在 macOS、Linux 与 Windows PowerShell 中相同。

## 测试与构建

```bash
npm test
npm run build
```

构建产物输出到 `frontend/dist`。FastAPI 检测到该目录后会在 `/` 直接提供静态页面；Docker 构建阶段也会自动生成并打包该目录。

## 说明

- 会话列表与可见消息保存在浏览器 `localStorage` 中，清除站点数据或更换浏览器后不会自动恢复。
- `VITE_DEMO_USER_ID` 默认用于本地请求；部署到公共环境前请在服务端完成身份认证与绑定。
- 使用 `VITE_API_BASE` 指向独立域名时，请确保后端允许该前端来源跨域访问。
