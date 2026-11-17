# 模型调用账本：从“调用几次”到“账是否可信”

## 对应面经

这项改动用于回答：一次 Query 调用了几次 LLM？花在哪些步骤？重试如何统计？
怎样验证没有漏记、重复累计或并发混账？后续策略对照能否使用这些数据？

原代码主要在答案生成节点累计 `response.usage`，并非完整请求用量。
现在 API 的 `token_usage` 采用账本已知用量汇总，新增 `llm_usage` 提供明细及完整性信息。
该实现为 AI 辅助开发，不能表述成独立手写框架底层，也不能宣称已经降低成本。

## 一个具体例子

SINGLE 的正常在线流程包含 classify、route、rewrite、generate、judge 五次调用。
固定测试让它们分别返回 11、17、23、31、41 Token，并让生成的前两次尝试失败。

```text
本次执行
  classify：1 次尝试，11 Token
  route：1 次尝试，17 Token
  rewrite：1 次尝试，23 Token
  generate：超时 → 503 → 成功 31 Token
  judge：1 次尝试，41 Token

逻辑调用 5 次，尝试 7 次，重试 2 次
已知输入 118，输出 5，总量 123
另有 2 次尝试的用量未知
```

这是合成数据和 MockTransport 实验，不是真实服务计费或模型质量结果。
未知用量不能填成“实际消耗为零”，也不能据此推导完整费用。

## 记录结构

```text
ExecutionLedger：一次聊天或一次政策任务执行
  └─ LLMCallRecord：一次逻辑 Provider 调用，独立 call_id
       └─ LLMAttemptRecord：每次请求尝试，attempt 从 1 开始
```

`execution_id` 每次生成；`trace_id` 关联当前请求；政策任务另带 `run_id`。
一个任务开始、失败后恢复分别有独立的执行编号；查询或重复恢复已完成结果不会重新产生模型调用。
原图状态中的 `token_usage` 字段仍保留以兼容现有节点和旧检查点；API 出口会用账本已知汇总替换它，
不会把二者相加。直接调用原始 graph 的实验需显式建立账本并读取报告，不能把该状态字段当作全链路成本。

主要字段：

| 字段 | 口径 |
|---|---|
| `logical_calls` | 已埋点 Provider 的逻辑调用数 |
| `attempts` / `http_attempts` | 全部尝试／HTTP 尝试；Fake 的合成尝试不算 HTTP |
| `retries` | 同一个逻辑调用内，第一次尝试以外的尝试数 |
| `known_tokens` | 各维度已观测数值的合计，不代表未知部分为零 |
| `unknown_usage_attempts` | 输入、输出、总量任一字段未知的尝试数 |
| `unknown_total_attempts` | 总量字段未知的尝试数 |
| `failed_calls` / `failed_attempts` | Provider 层失败，不等于用户任务失败 |
| `unattributed_calls` | 已捕获但没有操作标签的调用数，用于检查漏标签 |
| `output_issues` | JSON 提取／Pydantic 校验错误，关联调用和操作；不删除已观测用量 |

明细 `usage` 的未知字段为 null；真实返回的 0 保留为 0。
部分 usage（例如只有 total_tokens）保留已知总量，输入／输出仍为未知。
错误码、模型配置名、耗时和用量来源也会记录，不记录 Prompt、回答正文或密钥。

逻辑调用耗时包含重试等待；尝试耗时不包含后续退避等待。
执行耗时是墙钟时间，不能用并行子调用耗时之和替代。
`elapsed_ms` 是报告采样时的已用时间，不代表完整网络往返时延，也不替代原有 `latency.total_ms`。
HTTP 请求尝试数不等于服务端实际收到或计费次数，连接失败也可能占一次尝试。

## 代码职责

| 位置 | 作用 |
|---|---|
| `app/observability/llm_ledger.py` | ContextVar 隔离、操作标签、调用／尝试记录、汇总及复位 |
| `app/schemas/common.py` | 账本报告、明细、可空用量和错误响应模型 |
| `app/providers/deepseek.py` | generate 内部重试逐次埋点；stream 作为一次调用，不按片段重复记账 |
| `app/providers/fake.py` | 保留原类型与离线 marker，记录合成来源，支持固定测试用量 |
| `app/providers/json_parser.py` | 提取或校验错误单独标记，不把成功收到的 usage 丢掉 |
| `app/services/chat_service.py` | 每次 chat／stream 建独立账本，最终响应只采用一次账本合计 |
| `app/services/policy_runs.py` | 后台执行内建立账本，开始／恢复分别计量，保存最近一次执行报告 |

操作标签放在实际用途处，不根据 Prompt 文本猜测：

- classify_intent / classify：`IntentClassifier.classify`
- route_complexity / route：`AdaptiveRouter.route`
- retrieve_docs / rewrite：`QueryRewriter.rewrite`
- retrieve_docs / grade：`SelfRAGLoop._grade`
- plan_tasks / plan：`Planner.create_plan`
- generate_answer / generate：`generate_node`
- check_faithfulness / judge：`FaithfulnessChecker.check`
- check_faithfulness / correct：`self_correct_answer`
- compact_memory / summarize：`ConversationSummarizer.summarize`

这样同一检索节点中的 rewrite 与 grade、同一核验节点中的 judge 与 correct 可以区分。
没有用新对象包装 Provider，所以 `isinstance(OfflineLLMProvider)` 的原有分支仍然有效。

## 生命周期、失败与恢复

请求开始时创建新的可变账本并绑定 ContextVar，结束或异常时在 finally 复位。
LangGraph 内的异步任务继承当前执行上下文，共享本次账本；不同请求使用不同实例。
流式请求结束时等待内部工作流取消完成，避免账本结束后子调用仍继续写入。

`/chat/stream` 仍是原来的“完整生成、核验后分段输出”，其账本与普通聊天使用相同统计口径。
原生 Provider.stream 另外支持记录最终 usage（上游若提供）；没有 usage 或中途关闭时保留未知。
本次没有改成模型原始 Token 直接向用户流式输出，也没有改变原生流式接口的重试策略。

普通聊天明细通过响应返回；失败响应也尽可能保留已观测账本，日志只输出数值摘要。
普通聊天没有新增账本历史数据库或查询接口。Embedding、精排和业务工具不计入这个聊天 LLM 账本。
直接调用未埋点的新 Provider 不会自动获得统计，必须先接入；未归因计数不能检测所有未埋点后端。

政策任务的账本在后台 `_execute` 中建立，不在 HTTP 202 返回时结束。
SQLite 任务索引增加可空的 `last_ledger_json` 列，旧表通过增列兼容，不删除原任务。
保存最近一次执行报告，查询任务时可查看；运行期间可看到当前部分统计。
恢复时使用新账本，原检查点中生成节点累计的旧 Token 不再加入 API 汇总。

例如第一次完成生成、核验失败，恢复只调用一次 judge：恢复报告只统计这一次 judge。
开始恢复会清空上一份“最近执行”报告，不把它伪装成恢复阶段成本。
进程强退时尚未落盘的账本可能丢失；本版不保存完整执行历史，不能声称跨进程总费用完整。

本版没有记录价格、缓存计费字段或转换人民币，不能直接当作供应商账单。
Fake 的 `usage_source=synthetic` 明确表示合成数据；离线分支若实际调用了 Fake 也会记录，HTTP 次数仍为 0。

## 测试与实验

```powershell
python -m pytest -q tests/unit/test_llm_ledger.py tests/integration/test_llm_accounting.py tests/e2e/test_llm_usage_api.py
python -m eval.llm_ledger
python -m eval.policy_recovery
```

验收不是只让账本自己对账：先固定 11／17／23 等外部响应，再检查预定调用数和预期合计。
还覆盖：重试和未知用量、真实零、部分 usage、401 不重试、缺 key 不算 HTTP、
JSON 校验失败仍记 Token、错误 choices 重试、取消、并发共享 Provider 隔离、
MULTI 两轮归因、自纠错与复核、规划与摘要、SSE 关闭、后台任务、旧表兼容和恢复不重复累计。

对应面经可这样说：“原用量统计只覆盖答案生成，我借助 AI 补充了单次执行的调用账本，
通过 ContextVar 隔离并发请求，在 Provider 内记录每次尝试，在业务操作处标记用途。
报告区分已知用量和未知用量，并用固定响应与故障测试验证没有漏记或重复累计。
现已基于该账本补充固定 SINGLE／MULTI／自适应的政策策略对照，系统用量和离线裁判用量分别计量；单轮结果没有证明自适应全面更省或更准，见 [策略实验](21-strategy-comparison.md)。”

三个追问：

1. **为什么只在 generate 节点累加不够？** 意图、路由、改写、评分、核验等也会调用模型。
2. **一次调用重试两次怎么算？** 一个逻辑 call_id、三次 attempt；失败用量可能未知。
3. **为什么不能直接累加 checkpoint 中的 token_usage？** 恢复会带入旧状态，本次新调用必须单独统计。

练习：运行固定实验，在明细里找到 generate 的三次尝试，再解释“已知 123”为什么不等于“实际恰好 123”。
