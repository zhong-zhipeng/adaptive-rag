# 20 · AGENT 分支的原生 Function Calling

日期：2026-10-31。范围：把 AGENT 的模型侧 JSON steps 计划替换为原生工具调用协议，复用原来的执行器、确认、幂等和核验；没有实现 ReAct 或多工具并行。

## 改动前后

```text
改动前：Prompt 内列工具 → 模型正文输出 JSON steps → 应用解析成 AgentPlan

改动后：ToolRegistry 导出工具 Schema → 请求携带 tools／tool_choice
      → 模型返回 assistant.tool_calls
      → 应用将 function.name、arguments、id 转成 PlanStep
      → 原执行器校验并执行
      → 保留原 assistant 消息，并为每个 ID 回传 role=tool 的结果
      → 最终回答与忠实性核验
```

内部仍有 AgentPlan，这只是程序统一的执行结构。function.arguments 本来就是 JSON 字符串，仍需解析和校验；不能把“用了 json.loads”误认为还是旧的正文 JSON 计划。

接口机制依据：[DeepSeek Tool Calls](https://api-docs.deepseek.com/guides/tool_calls/)、[Chat Completions API](https://api-docs.deepseek.com/api/create-chat-completion/)。这些是外部协议文档，项目行为以源码和验证为准。

## 文件、函数与职责

| 实现位置 | 改动 |
|---|---|
| [providers/base.py](../app/providers/base.py) | 增加 NativeToolCall、LLMResponse.tool_calls；generate 接受 tools 和 tool_choice；保留可选 reasoning_content 供原消息回传 |
| [providers/deepseek.py](../app/providers/deepseek.py) | 请求原生工具参数，接受 content=null 的工具响应，解析调用并保留 usage；工具规划显式关闭 thinking，满足命名 tool choice 的接口要求 |
| [tools/registry.py](../app/tools/registry.py) | 导出按允许工具集合过滤的 Schema |
| [nodes/planner.py](../app/agents/nodes/planner.py) | 使用原生工具选择，解析参数、过滤工具；最多六次调用；明确写请求生成对应提案，仍不直接执行 |
| [schemas/agent.py](../app/schemas/agent.py) | PlanStep／ToolResult 携带 tool_call_id；AgentPlan 保存内部原始工具对话 |
| [nodes/executor.py](../app/agents/nodes/executor.py) | 保留参数校验、确认和幂等；成功、失败与备用工具结果都关联原调用 ID |
| [tools/calling.py](../app/tools/calling.py) | 为原消息中的每个调用构造对应结果；被过滤、未确认、参数非法或超限的调用标记未执行 |
| [nodes/generate.py](../app/agents/nodes/generate.py) | 携带完整 assistant／tool 消息生成最终 JSON 回答；不向该阶段提供新工具，不继续执行循环 |
| [services/chat_service.py](../app/services/chat_service.py) | 待确认记录额外保存原调用 ID 与消息，确认时由服务端恢复，不接受客户端传入这些内部数据 |
| [providers/fake.py](../app/providers/fake.py) | 支持确定性的原生调用响应与请求记录，用于程序测试 |

## 用户确认为什么仍然安全

用户首次发起“取消订单 ORD77001”，模型生成 cancel_order 调用后，程序创建 action_id 并返回确认卡片，执行器不执行写操作。

确认请求仍须匹配服务端记录中的用户、会话和有效期；规划节点直接取保存的工具、参数与原生调用上下文，不再调用规划模型。程序只执行绑定的那个操作；原批次中未执行的其他调用会以失败结果闭合，不能假装它们已完成。

三个标识要分开：

- tool_call_id：模型接口的一次工具调用标识，用于结果匹配。
- action_id：服务端生成的待确认业务操作标识，确认写操作时也优先用作幂等键。
- 账本 call_id：观测一次逻辑 LLM 调用的标识，与上面两者不是同一层。

确认记录仍在内存，有效期仍是 15 分钟；本次没有补充后端拒绝确认 API 或持久化确认，也没有解决任意并发 exactly-once。

## 实际验收发现的问题与修正

第一次真实验收中，模型对明确取消请求只选了 get_order，然后在最终回答里口头要求确认，没有产生真正的 ActionProposal。这说明原生协议只标准化工具调用格式，不保证完成业务流程。

因此当前对可用工具内、当前问题明确提出且含订单号的单一写请求，使用命名 tool_choice 约束模型生成该写工具提案；模型仍负责参数输出，程序继续校验并拦截等待确认。缺少目标、政策询问或明确否定写操作时不使用这种强制选择。否定与明确意图判断仍是轻量规则，不声称覆盖全部自然语言歧义。

后续真实接口验收通过：

| 请求 | 观察与程序状态 | 逻辑模型调用 |
|---|---|---:|
| 查演示订单状态 | 真实模型返回 get_order；工具结果按原 ID 回传 | 5 |
| 要求取消该订单 | 返回真实确认卡片，数据库仍为 paid | 3 |
| 带 action_id 确认 | 不重新规划；数据库变为 cancelled，取消审计记录一条 | 3 |

数据来自临时数据库内生成的订单，未访问真实订单或支付接口。检索为 Hash／词面降级，不是 BGE 质量测试；小样例不能当作整体成功率或费用收益。

## 验证与复现

修改前完整测试为 229 项通过；修改后当前工作区 258 项通过，mypy 检查 134 个源文件无错误，Ruff 检查和本次文件格式检查通过。工作区含六项既存未提交路由测试；只包含本次提交内容的独立快照也通过 252 项测试、mypy 和 Ruff。新增或扩展原生协议、确认和否定请求测试，包括：

- 原生 Schema 请求、content=null、多调用 ID、参数 JSON、未知工具、重复 ID／超长批次和无工具响应。
- 多个同名工具调用分别匹配结果，顺序执行上限、未执行失败回传、Pydantic 校验失败后的原有读工具降级。
- 确认前不写库、确认后不重新规划、重复确认复用、被 Skill 排除的写工具不执行。
- 普通聊天和 SSE、重试归因、已知与未知 usage、模型输出问题计量；SINGLE／MULTI 原路径继续回归。

入口：[原生工具单测](../tests/unit/test_native_tool_calling.py)、[原生流程集成测试](../tests/integration/test_native_tool_flow.py)。这些使用 Fake 或 MockTransport，不能冒充真实模型效果。

既有账本回归通过：五次逻辑调用、七次 HTTP 尝试、两次重试、两次总用量未知；政策恢复实验两项通过，恢复阶段均未重复检索。测试仍有一项依赖库关于后续反序列化默认值变更的预告警告，不是测试失败。

真实验收命令（会调用已配置聊天模型）：

```powershell
.\.venv_probe\Scripts\python.exe -m eval.native_tool_calling --live
```

[验收脚本](../eval/native_tool_calling.py) 检查模型确实返回过原生调用、消息 ID 配对、确认前后数据库状态及审计，防止把规则降级成功误当成原生调用成功。不打印凭据或完整模型输入。

## 实现要点

> 我将 AGENT 的工具选择接成原生 Function Calling：按 Skill 过滤工具 Schema，通过 tools 发送，读取 tool_calls 后转换为内部执行计划。执行仍由程序校验和控制，结果按 tool_call_id 回传。写操作保存原生调用上下文，确认后执行原操作。当前仍是一次选择后顺序执行，没有 ReAct 动态重新规划。

1. 为什么还需要 Pydantic？原生模式未启用 strict，且格式合法不等于业务合法；参数、订单归属和状态都需要检查。
2. 为什么 Function Calling 不等于 ReAct？前者是接口协议，后者是根据观察继续决策的循环；图中仍无执行到规划的回边。
3. 三次和五次调用还成立吗？正常成功查询通常五次；首次待确认三次，确认后通常三次。失败、自纠错、摘要和重试会改变实际次数，应读账本。

练习：在 MockTransport 测试中查看首次规划请求的 tools，再找出生成请求中一对 assistant.tool_calls 与 role=tool 消息，解释为什么它们使用相同 ID，而幂等键使用 action_id。

## 保留边界

- 原生调用只接在非流式 generate 工具规划；聊天 SSE 仍是节点进度与核验后的答案分段，未实现工具调用 delta 流。
- 没有 strict Beta Schema 转换；并非所有模型／第三方兼容服务都经过验证。
- 读操作仍顺序执行，没有通用依赖输出绑定；一轮里参数要提前确定。模型或接口失败时仍可回退静态 Skill／知识工具计划，不是模型动态纠错。
- 用户身份仍来自请求体，确认仍为内存保存，并发幂等缺口仍在；不能宣称生产级权限和执行保证。
- 原始调用消息是内部状态和待确认上下文，不是聊天长期记忆、普通 API 输出或账本日志。
