# 第七阶段：会话、澄清与记忆

这一阶段没有更换 LangGraph、FastAPI 或 SQLAlchemy，而是在原有分层上增加缺失能力。学习时按下面顺序读，不要一上来同时看所有文件。

## 1. 先理解三种“上下文”

1. 可信请求字段：`customer_id`、`identity_verified`、`order_id`、`ticket_id`、`customer_confirmed`。它们决定能否读取私有数据或提出动作。
2. 短期历史：最近几轮用户与助手消息，用来理解“它”“那个”“那保修呢”等指代。
3. 长期偏好：用户明确说过的回答语言或联系方式偏好。

最重要的边界是：短期历史和长期偏好都不能变成订单、付款、身份或审批事实。即使历史里出现 `order-001`，当前请求没有可信 `order_id` 时，退款仍必须询问订单号。

## 2. 推荐源码阅读顺序

### 第一步：数据契约

阅读 `src/serviceguard/agents/schemas.py`：

- `ConversationTurn` 是一条短期历史。
- `MemoryFact` 是一条进入 Agent 的只读偏好。
- `AgentRequest` 同时保留原始 `message` 和改写后的 `retrieval_query`。
- `OutcomeStatus.NEEDS_CLARIFICATION` 表示系统正在等用户补信息，不是失败。

### 第二步：上下文和澄清

阅读 `src/serviceguard/agents/context.py`：

- `contextualize_request()` 只在短问题包含指代词时拼接最近历史。
- 改写只作用于知识检索，不覆盖原始消息。
- `assess_clarification()` 在目标或意图不足时生成一个明确问题。
- 退款和换货缺订单或工单时，任何 Agent 都不能先调用工具猜答案。

### 第三步：编排入口

阅读 `src/serviceguard/agents/orchestration.py`：

- 四种模式都先调用相同的上下文化和澄清守卫。
- 自适应多 Agent 图多了 `clarify` 节点，但这个节点不调用工具。
- `context_rewriter`、`memory_guard` 和 `clarification_guard` 会进入可观察轨迹。
- `smart_hybrid` 仍只把高风险动作交给多 Agent。

### 第四步：会话数据库

依次阅读：

1. `src/serviceguard/infrastructure/orm.py` 中的 `Conversation`、`ConversationMessage`、`CustomerMemory`。
2. `src/serviceguard/infrastructure/repositories.py` 中的两个对应仓储。
3. `src/serviceguard/application/conversation_service.py`。
4. `src/serviceguard/application/memory_service.py`。

注意 `(conversation_id, sequence_no)` 唯一约束如何保证消息顺序，以及每个查询为什么都带 `customer_id`。

### 第五步：可信身份

阅读：

1. `src/serviceguard/application/session_service.py`。
2. `src/serviceguard/api/dependencies.py`。
3. `src/serviceguard/api/routes.py` 中的 `/api/session` 和 `/api/agent/respond`。

访问码先换取有签名、有时效的令牌。聊天正文不再接受 `customer_id` 和 `identity_verified`，因此攻击者不能只修改 JSON 就冒充其他顾客。人工审批另用 `reviewer` 角色令牌，顾客令牌无法批准自己的高风险动作。

这是本地演示认证，不是生产登录。生产环境应替换为 OAuth、OIDC 或公司 SSO。

### 第六步：失败事务

阅读 `src/serviceguard/application/agent_service.py`：

- 外层事务保存顾客消息和运行记录。
- Agent 工具在 `begin_nested()` 保存点内执行。
- 模型异常时保存点回滚，已创建的工单或审批不会残留。
- 系统再把同一次运行标记成 `FAILED`，留下异常类型和耗时。

## 3. 用 API 串起一次请求

一次网页请求的实际顺序是：

```text
演示访问码 -> 签名令牌 -> 打开/校验会话 -> 读取最近历史
-> 保存用户原话 -> 提取白名单偏好 -> Agent 上下文化
-> 必要时澄清，否则路由和调用工具 -> 保存运行、证据和回答
```

## 4. 为什么最终版不是“所有请求都多 Agent”

30 题业务集上单 Agent 和自适应多 Agent 都通过，但后者平均模型调用更多。新增 7 题会话安全集也全部通过，单 Agent 平均模型节点 0.86，多 Agent 为 1.86。澄清、身份和资源归属是确定性规则问题，增加 Agent 不会自动变安全。

因此最终结论是：

- 公开知识、普通多轮和私有查询：单 Agent。
- 退款、换货等高风险动作：多 Agent 增加独立政策复核。
- 身份、确认、归属、审批：始终由确定性 Python 代码控制。

## 5. 你可以亲手验证的四个练习

1. 先问“WiFi 离线怎么办”，再问“那保修呢”，观察 `query_rewritten=true`。
2. 只说“帮我处理一下”，观察状态为 `needs_clarification` 且工具调用为 0。
3. 第一轮消息写订单号，第二轮说“那就退了吧”但不填订单号，观察系统仍会询问订单号。
4. 发送“以后请用英文回答”，打开 `/api/memories` 查看记忆，再删除它。

运行专门评测：

```powershell
.\.venv\Scripts\python.exe scripts\evaluate_conversation_safety.py
```
