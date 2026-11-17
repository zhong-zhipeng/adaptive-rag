# 政策问答检查点与恢复

## 一个能观察的场景

用户问“七天无理由退货需要满足什么条件？”。系统完成检索后、生成答案前进程中断。
重新启动后，使用原任务标识恢复，继续生成和核验答案，不再重复已经完成的检索节点。

这项功能使用 LangGraph 的 SQLite checkpointer，不是手工把答案缓存下来，也不是 ReAct。
原 `/chat` 和 `/chat/stream` 没有自动获得恢复能力；请使用以下独立 API。

## 请求链路与职责

```text
POST /policy/runs
  → 保存任务索引，生成 run_id
  → HTTP 202 返回任务标识，后台开始执行；客户端轮询任务状态
  → 以 run_id 作为 thread_id 启动政策图
  → 护栏 → 意图 → 路由 → 检索 → 生成 → 核验 → 压缩
  → 保存最终结果

POST /policy/runs/{run_id}/resume
  → 检查任务归属、执行状态和检查点
  → 用原 thread_id 和输入 None 恢复待执行节点
  → 保存最终结果
```

- `app/agents/graph.py`：`build_graph(policy_only=True, checkpointer=...)` 复用现有节点。
  政策图不注册 `plan_tasks`、`execute_tools`，路由仅接受 SINGLE／MULTI 或拒答。
- `app/infra/policy_checkpoints.py`：管理 `AsyncSqliteSaver`、任务索引及连接生命周期。
  OS 文件锁排除同文件的第二个进程；进程退出后锁释放，下次启动把遗留的 running 标记为 interrupted。
- `app/services/policy_runs.py`：开始、查询、恢复；每任务执行互斥、超时、异常状态与结果复用。
- `app/api/routes/policy_runs.py`：提供三个 JSON API。没有增加前端恢复按钮或新的 SSE 协议。

每个任务使用不同的 `run_id/thread_id`，避免同一聊天里的新问题覆盖旧任务。
恢复不重新调用 `_initial_state`，也不接收客户端任意状态或替换问题。
任务内的消息和证据在检查点中保存，不额外写入原聊天记录表；这是任务恢复，不是跨任务会话记忆。

## API 与手动验收

默认开启：`POLICY_CHECKPOINT_ENABLED=true`。
默认文件：`POLICY_CHECKPOINT_PATH=data/local/policy_checkpoints.sqlite3`。
每次开始或恢复最多执行 `POLICY_RUN_TIMEOUT_SECONDS=300` 秒。

先安装项目依赖：`python -m pip install -e ".[dev]"`，然后按原方式启动 API。
在 `/docs` 中也能调用三个接口。

```powershell
$base = 'http://127.0.0.1:8002/api/v1/policy/runs'
$payload = @{message='七天无理由退货需要满足什么条件？'; user_id='demo-user'} | ConvertTo-Json
$run = Invoke-RestMethod -Method Post -Uri $base -ContentType 'application/json; charset=utf-8' -Body ([System.Text.Encoding]::UTF8.GetBytes($payload))
$run
do {
    Start-Sleep -Milliseconds 200
    $run = Invoke-RestMethod -Uri "$base/$($run.run_id)?user_id=demo-user"
} while ($run.status -eq 'running')
$run
$resume = @{user_id='demo-user'} | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri "$base/$($run.run_id)/resume" -ContentType 'application/json' -Body $resume
```

接口：

| 方法 | 路径 | 输入与结果 |
|---|---|---|
| POST | `/api/v1/policy/runs` | `message,user_id`；HTTP 202 返回任务标识，后台执行，实际结果查询 `status` |
| GET | `/api/v1/policy/runs/{run_id}?user_id=...` | 查询状态、检查点、后续节点、证据数量及最终结果 |
| POST | `/api/v1/policy/runs/{run_id}/resume` | 只接收 `user_id`；已完成直接返回保存结果，正在执行返回 409 |

状态为 running、failed、interrupted、completed 或 rejected。失败后仍返回任务标识，
通过 `resumable` 判断能否恢复。不存在或归属不符统一返回 404。
订单查询、取消订单及普通问候会被政策路由拒绝（`status=rejected,error_code=POLICY_ONLY`）。
原有护栏拒答仍可正常结束。模型判断成 AGENT 的问题也不会执行任何业务工具。

用户执行完成后重启 API，再查相同任务，应仍得到已保存结果。
要验证“中途失败后恢复”，运行下面的隔离实验，不要为线上接口增加故障注入参数。

## 故障恢复评测

```powershell
python -m pytest -q tests/integration/test_policy_recovery.py tests/e2e/test_policy_runs_api.py
python -m eval.policy_recovery
```

独立进程实验对 SINGLE、MULTI 各使用一个合成问题：

1. 进程 A 正常执行，得到对照答案。
2. 进程 B 检索完成，确认检查点已保存后调用 `os._exit(23)`，跳过所有清理逻辑。
3. 进程 C 打开原 SQLite 文件，检查任务为 interrupted，然后恢复。
4. 统计恢复阶段的检索调用次数，并比较答案、引用、策略、拒答状态是否与对照一致。

实验不读取开发者 `.env`、不调用外部模型、不下载权重。
使用 OfflineLLMProvider、hash embedding 和 lexical reranker，只证明恢复行为及确定性输出一致，
不证明真实模型质量、节省 Token 或线上故障恢复率。测试数据和数据库均位于隔离目录。

2026-10-28 的执行结果：

| 场景 | 中断前保存片段 | 恢复阶段检索调用 | 答案与引用对照一致 |
|---|---:|---:|---|
| SINGLE | 3 | 0 | 是 |
| MULTI | 5 | 0 | 是 |

此外测试覆盖持久化重开、不同用户及任务隔离、并发恢复、重复恢复结果复用、超时、请求取消、
业务工具路径拒绝和功能开关。完成检查点已保存但任务结果索引写入失败时，也可恢复索引而不重跑生成。

## 实现边界

- 不开放 AGENT／写操作恢复。原业务事务在整图结束后提交，检查点与业务数据库不构成同一事务。
  不能仅凭 checkpoint 承诺取消、退款等操作恰好执行一次。
- 每个文件只支持一个 API 进程。本功能在 `docker-compose.multi.yml` 中明确关闭。
  容器重建后保留数据需要挂载该目录；多实例共享恢复应另行设计共享存储和并发控制。
- 只在图节点边界恢复。MULTI 的多轮检索仍在单个节点内，若中断发生在该节点内部，节点可能重跑。
- 原生成节点会捕获部分模型异常并降级回答，此时任务正常完成，不会为了恢复而强行改成失败。
- 恢复以保存的状态继续，不重新验证知识库版本。代码／模型／知识库升级后的兼容恢复尚未实现。
- 沿用项目中客户端传入 `user_id` 的演示约定。归属检查不是身份认证；生产接入需要可信登录身份。
- 尚无检查点定期清理或跨任务长期记忆；单次执行的账本见 [18](18-llm-accounting-ledger.md)。固定 SINGLE／MULTI／自适应的政策收益对照已补充，协议和实测边界见 [21](21-strategy-comparison.md)。
- 结果中的 `latency.total_ms` 是本次开始／恢复尝试的耗时，不累计进程中断前的耗时；
  其他阶段字段可能来自前次保存状态。Token 字段现由本次执行账本汇总，恢复前的旧用量不再加入；
  这仍不等于整个任务的跨进程成本，未知用量也不能视为零。
- checkpoint 不会自动提高回答质量，也不会自动把旧项目变成 ReAct。

## 实现要点

可以说：“我为政策问答增加了持久化检查点和恢复接口，并通过独立进程故障注入验证，
检索完成后进程退出，新进程可以继续生成回答，恢复阶段不重复检索。当前只支持政策任务，
没有开放业务写操作恢复。”这是 AI 辅助实现，不应表述为独立手写框架底层。

三个追问：

1. **为什么不用 MemorySaver？** 内存检查点进程重启会丢失，本场景需要文件持久化。
2. **为什么 thread_id 不直接等于会话 ID？** 当前以单次任务为恢复单位，新问题不能覆盖旧任务。
3. **为什么不恢复订单写操作？** 需要先设计检查点、业务提交和幂等之间的一致性边界。

练习：运行离线实验，找到 `generate_answer` 是恢复起点的证据，再解释为什么
“MULTI 检索中途失败”与“MULTI 检索已经完成后失败”的重跑范围不同。已讲解不代表已掌握。
