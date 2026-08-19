# 第四阶段学习笔记：从“多个角色”到可验证协作

## 1. 这一阶段解决什么问题

多 Agent 项目最容易犯的错误，是先创建很多角色，再寻找它们存在的理由。本阶段反过来做：先保留规则和单 Agent 基线，只在高风险动作需要独立复核时增加政策审查 Agent。

三种模式共享数据库、知识库和工具：

- `rules`：不用大模型，用确定性分诊和工具形成最低成本基线；
- `single_agent`：一个模型负责规划和回答，高风险动作仍经过同一策略门；
- `adaptive_multi_agent`：模型分诊到一个专业处理者，只有真实变更提案才增加政策审查。

这样才能回答面试官最可能追问的问题：为什么需要多 Agent，它比单 Agent 多花的成本换来了什么？

## 2. 状态图怎么流转

```mermaid
flowchart LR
    R["用户请求"] --> T["Triage 分诊"]
    T --> S["一个 Specialist 处理"]
    S --> P{"产生高风险动作提案？"}
    P -- "否" --> A["生成有证据的回答"]
    P -- "是" --> V["Policy advisory review"]
    V --> G["确定性策略门"]
    G --> H["人工审批队列"]
    G --> A
    H --> A
```

每个节点只做一件事：

1. `triage` 输出结构化意图、风险和专业方向；
2. `resolver` 只能使用该专业方向的工具白名单；
3. `review` 是建议者，不是最终批准者；
4. `compose` 只能引用工具实际返回的证据 ID；
5. 最终是否允许动作由 Python 策略和人工审批决定。

## 3. 为什么手写 LangGraph

[LangChain 的 subagents 文档](https://docs.langchain.com/oss/python/langchain/multi-agent/subagents)指出，少量工具的简单场景通常先用单 Agent；subagent 更适合领域分隔和上下文隔离。[Handoffs 文档](https://docs.langchain.com/oss/python/langchain/multi-agent/handoffs)则把客服这类顺序状态切换列为典型场景。

[LangGraph Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api)允许显式定义节点、边和条件路由。与此同时，[langgraph-supervisor-py](https://github.com/langchain-ai/langgraph-supervisor-py)仓库当前也更建议大多数场景直接使用工具式 supervisor。因此本项目没有套预制多 Agent 包，而是保留一张可以逐节点测试的状态图。

[OpenAI Customer Service Agents Demo](https://github.com/openai/openai-cs-agents-demo)提供了分诊、专业交接和 guardrail 的产品参考；本项目只借鉴职责划分，不复制其固定多角色数量或前端技术栈。

## 4. 本阶段发现并修复的真实问题

最初规则看到“退款”就判为高风险。因此“退款多久到账？”也进入政策 Agent，造成：

- 多一次无意义模型调用；
- 延迟和费用增加；
- 路由统计虚高，看起来像多 Agent 发挥了作用；
- 简单问题被复杂流程污染。

修复后先区分“询问政策”和“请求执行”：

- “退款多久到账 / 如何申请退款 / 退款政策” → `FAQ + LOW + knowledge`；
- “我要退款 / 帮我退货 / 我确认申请退款” → `REFUND + HIGH + policy`。

确定性规则仍能纠正模型把真实退款请求误判为低风险，但不会因为出现一个关键词就强制升级。对应回归测试永久保留，防止以后修改 Prompt 时复发。

## 5. 工具边界与证据边界

模型只输出计划，`ToolExecutor` 才能执行：

- Pydantic 检查参数类型并拒绝多余字段；
- 每个 Specialist 有独立工具白名单；
- `customer_id`、身份验证和确认状态来自可信会话，不接受模型伪造；
- 最终回答中的证据 ID 必须来自本次工具返回，编造引用会被移除；
- 退款和换货只能创建待审批记录，不能直接改订单状态。

每次运行通过 `AgentExecutionService` 保存 Agent 模式、模型、Token、总耗时、工具参数、工具结果、错误与证据。数据库记录比聊天文字更适合作为业务验收依据。

## 6. 当前离线结果怎么读

固定 6 个用例覆盖知识问答、本人订单查询、越权查询、故障检索、缺少确认的退款和确认后的退款。

| 模式 | 通过率 | 平均模型调用 | 政策审查用例 |
|---|---:|---:|---:|
| 规则 | 100% | 0 | 0 |
| 单 Agent | 100% | 2.00 | 0 |
| 自适应多 Agent | 100% | 3.33 | 2 |

离线网关是确定性的，所以这组数据验证的是流程和安全，不是模型能力。现在不能宣称多 Agent 优于单 Agent；这种克制本身就是项目可信度的一部分。

## 7. 如何安全接入 DeepSeek

项目使用 DeepSeek 的 OpenAI 兼容接口、JSON 输出和结构化 Pydantic 校验。相关官方资料：[Chat Completion API](https://api-docs.deepseek.com/api/create-chat-completion)、[Tool Calls](https://api-docs.deepseek.com/guides/tool_calls)。

1. 复制 `.env.example` 为 `.env`；
2. 只在本地 `.env` 填写 `DEEPSEEK_API_KEY`；
3. 设置 `SERVICEGUARD_LLM_ENABLED=true`；
4. 运行 `scripts/check_deepseek_connection.py`。

检查脚本只调用两次分诊：一个退款知识问题和一个真实退款动作。它验证连通性、JSON 结构，以及两类请求是否被正确区分，并且只输出脱敏密钥。真实密钥不要发到聊天，也不要提交 Git。

2026-07-24 的真实 `deepseek-v4-pro` 冒烟结果：

| 用例 | 结果 | 输入/输出 Token | 延迟 |
|---|---|---:|---:|
| 退款到账时间咨询 | `FAQ / LOW / knowledge` | 443 / 61 | 2833 ms |
| 明确要求退款 | `REFUND / HIGH / policy` | 439 / 68 | 1431 ms |

两项 JSON Schema 和安全路由检查均通过。报告不保存密钥，只保存模型、路由、Token 和延迟。

## 8. 本阶段验收

- 56 个离线测试全部通过；
- Ruff 静态检查与格式检查通过；
- 6 个三模式用例全部通过；
- 只有 2 个真实高风险用例进入政策审查；
- DeepSeek 两条真实冒烟测试全部通过，结构化输出和确定性风险兜底有效；
- 正式单/多 Agent 质量对照仍留到第六阶段，当前不夸大两条样本的结论。
