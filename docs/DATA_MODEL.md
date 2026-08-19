# 数据模型

## 1. 核心表

| 表 | 关键字段 | 用途 |
|---|---|---|
| `customers` | `id`, `name`, `email`, `phone_hash`, `member_level` | 顾客身份和会员信息 |
| `products` | `id`, `model`, `name`, `warranty_months` | 产品与保修基础数据 |
| `orders` | `id`, `customer_id`, `status`, `paid_at`, `delivered_at` | 订单主表 |
| `order_items` | `id`, `order_id`, `product_id`, `quantity`, `price` | 订单商品 |
| `devices` | `id`, `customer_id`, `product_id`, `serial_no`, `activated_at` | 已激活设备 |
| `tickets` | `id`, `customer_id`, `order_id`, `intent`, `risk`, `status`, `assignee_id` | 售后工单 |
| `ticket_messages` | `id`, `ticket_id`, `sender_type`, `content`, `created_at` | 正式工单消息与内部备注 |
| `conversations` | `id`, `customer_id`, `ticket_id`, `status`, `last_message_at` | 可跨多轮、可先于工单存在的顾客会话 |
| `conversation_messages` | `id`, `conversation_id`, `sequence_no`, `sender_type`, `run_id`, `content` | 会话中的顾客、AI 和人工客服消息 |
| `customer_memories` | `id`, `customer_id`, `key`, `value`, `verified`, `source_conversation_id`, `expires_at` | 用户明确表达且在白名单内的长期偏好 |
| `approvals` | `id`, `ticket_id`, `action_type`, `status`, `reviewer_id`, `reason` | 人工审批 |
| `audit_logs` | `id`, `actor_type`, `actor_id`, `action`, `before_json`, `after_json` | 不可省略的审计记录 |
| `agent_runs` | `id`, `ticket_id`, `mode`, `model`, `tokens`, `cost_rmb`, `latency_ms`, `status` | Agent 运行统计 |
| `tool_calls` | `id`, `run_id`, `tool_name`, `arguments_json`, `result_json`, `status` | 工具调用证据 |
| `evidence_refs` | `id`, `run_id`, `source_type`, `source_id`, `excerpt` | 回答与动作依据 |

## 2. 关键关系

```text
customer 1 ── n orders 1 ── n order_items
customer 1 ── n devices
customer 1 ── n tickets 1 ── n ticket_messages
customer 1 ── n conversations 1 ── n conversation_messages
customer 1 ── n customer_memories
ticket   1 ── n conversations
ticket   1 ── n approvals
ticket   1 ── n agent_runs 1 ── n tool_calls
agent_run 1 ── n evidence_refs
agent_run 1 ── n conversation_messages
```

## 3. 设计约束

- 订单和工单状态使用显式枚举，不保存任意字符串。
- 金额使用整数“分”或数据库定点数，禁止浮点金额。
- 日志不保存完整 API Key、身份证件或明文支付信息。
- 工具查询默认按当前认证用户过滤，不能让模型自己拼接用户范围。
- 删除操作优先使用软删除或状态变更，保留审计证据。
- `agent_runs` 保存模式和版本，使不同实验可以复现。
- 会话消息以 `(conversation_id, sequence_no)` 保证同一会话中的稳定顺序。
- 会话可以关联工单，但不依赖工单才能创建；这样用户在正式建单前也能连续对话。
- AI 消息可通过 `run_id` 追溯到工具调用和证据，顾客消息的 `run_id` 为空。
- `ticket_messages` 是正式工单记录，`conversation_messages` 是前台多轮会话，两者不能混为一张表。
- `customer_memories` 只允许语言和联系方式偏好；订单、付款、身份与审批永远不能从记忆读取。
- 用户可以列出和删除自己的记忆；所有读写同时匹配 `memory_id` 和当前 `customer_id`。

## 4. 第一批种子数据

第二阶段已实现幂等种子脚本：5 名顾客、8 个产品、20 个订单、10 台设备和 3 张覆盖物流、故障排查、换货场景的初始工单。所有姓名、联系方式、订单和设备信息均为虚构测试数据。

## 5. 数据库版本与访问边界

- Alembic 迁移可从空 SQLite 数据库创建 15 张业务与可观测性表，以及 1 张迁移版本表。
- 应用层不把原始 SQL 暴露给 Agent；Agent 后续只能调用参数受限的业务工具。
- 私有订单查询必须同时带 `order_id` 和当前认证的 `customer_id`，仓储层负责强制过滤。
- 私有会话查询必须同时带 `conversation_id` 和当前认证的 `customer_id`；关联工单也必须属于同一顾客。
- 每个请求使用统一事务；Agent 内部另有保存点，异常时回滚工具副作用并保留失败运行。
- 种子数据与测试数据库文件不进入 Git，可随时由迁移和脚本重新生成。
