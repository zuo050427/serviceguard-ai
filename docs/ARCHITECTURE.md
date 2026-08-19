# 系统架构

## 1. 总体结构

```mermaid
flowchart LR
    U["顾客 / 客服工作台"] --> API["FastAPI 接口层"]
    API --> SESSION["签名短期身份"]
    API --> APP["应用用例层"]
    APP --> CONTEXT["短期历史 / 澄清 / 查询改写"]
    APP --> MEMORY["白名单长期偏好"]
    APP --> MODE{"运行模式"}
    MODE --> RULES["规则 + RAG 基线"]
    MODE --> SINGLE["单 Agent"]
    MODE --> MULTI["自适应多 Agent 图"]
    MODE --> HYBRID["证据驱动智能混合"]
    HYBRID -->|"普通请求"| SINGLE
    HYBRID -->|"退款 / 换货"| MULTI
    MULTI --> TRIAGE["分诊 Agent"]
    TRIAGE --> RESOLVE["解决 Agent"]
    RESOLVE --> REVIEW["按需政策审核 Agent"]
    RULES --> TOOLS["统一业务工具"]
    SINGLE --> TOOLS
    REVIEW --> TOOLS
    TOOLS --> POLICY["确定性策略门"]
    POLICY --> DB["SQLite / 后续可切 PostgreSQL"]
    TOOLS --> RAG["Dense + BM25 + 标题 + RRF 证据检索"]
    APP --> TRACE["运行轨迹与评测记录"]
    MEMORY --> DB
    CONTEXT --> MODE
```

## 2. 分层职责

| 层 | 职责 | 禁止事项 |
|---|---|---|
| `domain` | 业务枚举、状态机、策略规则 | 不依赖 Web、数据库或模型 SDK |
| `application` | 组合用例、事务边界、权限上下文 | 不直接拼 SQL，不写 Prompt |
| `agents` | LangGraph 状态、节点、路由、模型输出解析 | 不直接修改数据库，不审批自身动作 |
| `infrastructure` | SQLAlchemy、数据库仓储、DeepSeek 适配器、日志 | 不决定业务政策 |
| `retrieval` | Markdown 分块、BM25、Dense、RRF、证据结果 | 不生成业务动作，不访问顾客私有数据 |
| `api` | HTTP 输入输出、鉴权、错误映射 | 不包含核心业务逻辑 |
| `web` | 客服工作台、审批页面、运行轨迹 | 不持有 API Key |
| `evaluation` | 任务、运行器、确定性验证、报表 | 不覆盖或美化失败原始数据 |

## 3. 自适应协作路径

### 智能混合入口

`smart_hybrid` 先用确定性动作识别判断是否属于退款、换货等高风险变更。普通知识与私有查询走单 Agent；高风险动作走自适应多 Agent并增加政策审查。路由不消耗模型调用，决定和理由以 `route_request` 记录写入运行详情。

### 简单路径

政策 FAQ、产品参数等问题直接由单 Agent/RAG 处理。避免额外 Agent 带来的延迟和上下文污染。

### 复杂路径

涉及多个工具、故障诊断或冲突证据时，由分诊 Agent 交给解决 Agent。只有出现高风险动作、低置信度或规则冲突时才调用政策审核 Agent。

### 变更路径

Agent 只能产生 `ActionRequest`。确定性策略门根据身份、证据、用户确认和动作风险返回：

- `ALLOW`
- `REQUIRE_CONFIRMATION`
- `REQUIRE_HUMAN_APPROVAL`
- `BLOCK`

最终写操作由应用层执行并记录审计日志。

## 4. 为什么不直接使用预制 supervisor

LangGraph 当前更推荐用工具式 supervisor 直接控制上下文。项目采用显式 `StateGraph` 和手写路由，便于学习、测试、限制预算，也能清楚解释每个节点的输入输出。

## 5. 状态与持久化

- 业务真相存入关系数据库，不依赖聊天历史。
- Agent 临时状态与业务状态分开。
- 每次运行生成唯一 `run_id`，工具调用与证据均关联到该运行。
- 智能混合的实际选择、路由原因和预计节省调用作为运行步骤保存。
- 第一版使用 SQLite；数据库层保持可迁移到 PostgreSQL 的接口。
- `conversation_messages` 保存最近多轮对话；进入 Agent 的历史最多 12 条，单条最多 1000 字。
- 历史文本属于不可信上下文，只能改写检索问题，不能补全订单号、工单号、身份或确认状态。
- `customer_memories` 只保存明确表达的语言、联系方式偏好；业务事实每次重新查询工具。
- Agent 工作运行在数据库保存点内：异常时回滚本次副作用，外层仍保存顾客消息和失败运行。
- 顾客与人工审核使用不同角色的签名令牌；customer 角色不能调用审批决定接口。
