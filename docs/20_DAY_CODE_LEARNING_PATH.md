# ServiceGuard AI：20 天源码学习路线

这份路线按“依赖从少到多”安排，适合只掌握 Python 基础、希望通过项目学习后端与 AI 应用开发的人。不要从 LangGraph 或网页开始硬啃；先理解业务规则和数据，再看 Agent 如何调用它们。

## 一、先记住整个调用链

```text
浏览器表单
  → FastAPI 路由
  → AgentExecutionService
  → 规则 / 单 Agent / 多 Agent / 智能混合
  → ToolExecutor
  → SupportToolbox
  → SupportService / Repository / Retriever
  → SQLite 与知识库
  → 证据、审批、回答和运行记录
```

学习时始终问自己三个问题：数据从哪里来、这一层允许做什么、结果交给谁。

## 二、每天固定学习方法

每天建议 2.5～3.5 小时：

1. 20 分钟：复述昨天的调用链，不看笔记。
2. 50 分钟：按当天顺序阅读源码，只标记输入、输出和异常。
3. 50 分钟：阅读对应测试，先猜结果，再运行测试。
4. 40 分钟：打断点执行一个真实用例，观察变量变化。
5. 30 分钟：完成一个小练习，并用自己的话写 5 句话总结。

第一遍不要逐行背代码。先掌握文件职责和调用关系，第二遍再研究具体语法。

## 三、20 天学习安排

### 第 1 天：项目地图与必须补齐的 Python

按顺序阅读：

1. `README.md`
2. `docs/PRODUCT_REQUIREMENTS.md`
3. `docs/ARCHITECTURE.md`
4. `pyproject.toml`
5. `src/serviceguard/settings.py`
6. `tests/test_settings.py`

今天只补这些 Python 知识：模块导入、函数参数、类型标注、`dataclass`、`Enum`、异常、上下文管理器。

断点：`Settings.from_env()`。

练习：解释为什么默认关闭 LLM，以及为什么 API Key 不能直接写在代码中。

验收：能画出项目目录图，能说清 `src`、`tests`、`scripts`、`docs` 各自用途。

### 第 2 天：领域枚举与不可变数据

按顺序阅读：

1. `src/serviceguard/domain/enums.py`
2. `src/serviceguard/domain/models.py`
3. `tests/test_domain_models.py`

重点语法：`StrEnum`、不可变 `dataclass`、`__post_init__`、值对象验证。

练习：新增一个错误的负金额或空证据对象，观察为什么会抛异常，然后撤销实验代码。

验收：能解释 `AgentMode`、`Intent`、`RiskLevel`、`EvidenceRef` 分别解决什么问题。

### 第 3 天：确定性策略门与工单状态机

按顺序阅读：

1. `src/serviceguard/domain/policy.py`
2. `tests/test_policy.py`
3. `src/serviceguard/domain/ticket_workflow.py`
4. `tests/test_ticket_workflow.py`

断点：`evaluate_action()` 和 `require_transition()`。

练习：手工列出退款必须经过的身份、证据、确认、人工审批四道门。

验收：能解释为什么高风险授权不能交给 LLM 自己决定。

### 第 4 天：数据库连接与 ORM 表结构

按顺序阅读：

1. `src/serviceguard/infrastructure/database.py`
2. `src/serviceguard/infrastructure/orm.py`
3. `docs/DATA_MODEL.md`

重点知识：SQLAlchemy `Engine`、`Session`、事务、主键、外键、一对多关系、索引。

断点：`Database.session()`。

练习：选择 `Customer → Order → OrderItem → Product`，画出关系图。

验收：能解释为什么一次请求使用一个数据库 Session，以及异常时为什么要回滚。
事务边界要对其请求边界成功--请求完成所有修改落库，失败--中间一步抛出异常全部回滚，防止脏数据数据库回到请求前干净状态。如果多请求公用一个sessionA请求改了，B请求还没提交A的脏数据会漏给B彻底崩掉
两个线程同时进行会有数据竞争，对象状态混乱以及谁最后完成谁说了算，会使前面进程的覆盖丢失
连接池一直不关闭容易超时

### 第 5 天：仓储、种子数据与数据库迁移

按顺序阅读：

1. `src/serviceguard/infrastructure/repositories.py`
2. `src/serviceguard/infrastructure/seed.py`
3. `scripts/init_demo_db.py`
4. `migrations/env.py`
5. `migrations/versions/81ee252a8198_initial_schema.py`
6. `migrations/script.py.mako`（只了解它是迁移模板，不必逐行研究）
7. `tests/test_database.py`
8. `tests/test_migrations.py`

断点：`OrderRepository.get_for_customer()`、`seed_demo_data()`。

练习：找出 `order-001` 属于谁，再说明 `cust-002` 为什么读不到它。

验收：能区分 ORM、Repository、Migration、Seed Data。

### 第 6 天：应用服务层

按顺序阅读：

1. `src/serviceguard/application/support_service.py`
2. `src/serviceguard/application/dashboard_service.py`

重点：应用服务负责组合仓储和事务内的业务步骤，但不负责 Prompt 和网页。

断点：`SupportService.get_customer_order()`、`request_approval()`、`review_approval()`。

练习：从“批准退款”反向追踪到审批记录、工单状态和审计日志。

验收：能解释 Service 和 Repository 的区别。

### 第 7 天：Agent 能调用的安全工具

按顺序阅读：

1. `src/serviceguard/application/tools.py`
2. `tests/test_tools.py`

断点：`get_my_order()`、`propose_action()`、`_evidence_is_accessible()`。

练习：分别解释伪造证据、跨顾客订单、未验证身份会在哪一行被拒绝。

验收：能解释为什么 Tool 不是普通函数集合，而是 Agent 与业务系统之间的安全边界。

### 第 8 天：RAG 数据模型与 Markdown 分块

按顺序阅读：

1. `knowledge_base/00_产品概述.md`
2. `knowledge_base/03_退换货政策.md`
3. `knowledge_base/17_故障排查指南.md`
4. `src/serviceguard/retrieval/models.py`
5. `src/serviceguard/retrieval/loader.py`

只抽样读 3 篇知识文档，其余 17 篇知道用途即可。

断点：`load_markdown_documents()`、`split_markdown_documents()`。

练习：选一段退款政策，手工写出它分块后的 `source`、`heading`、`text` 和证据 ID。

验收：能解释 Document、Chunk、SearchHit、Evidence 的区别。

### 第 9 天：BM25、标题索引与 RRF

按顺序阅读：

1. `src/serviceguard/retrieval/lexical.py`
2. `src/serviceguard/retrieval/service.py`
3. `tests/test_retrieval.py`

重点概念：分词、BM25、候选集合、倒数排名融合 RRF、来源去重。

断点：`reciprocal_rank_fusion()`、`diversify_sources()`、`KnowledgeRetriever.search()`。

练习：用纸算两个结果列表的简化 RRF 分数。

验收：能解释为什么不能只靠向量相似度，以及为什么同一来源不能占满 Top-5。

### 第 10 天：Dense 检索与检索评测

按顺序阅读：

1. `src/serviceguard/retrieval/dense.py`
2. `src/serviceguard/evaluation/retrieval.py`
3. `evaluation/retrieval_cases.json`
4. `scripts/evaluate_retrieval.py`
5. `scripts/evaluate_retrieval_ablation.py`
6. `tests/test_retrieval_evaluation.py`
7. `docs/RAG_MIGRATION.md`

重点指标：Recall@5、MRR、NDCG@5。先会解释含义，不必背公式。

练习：挑一条失败问题，判断问题来自分块、召回还是验证标准。

验收：能说清为什么旧项目加 Re-rank 后反而变差，以及为什么要保留消融实验。

### 第 11 天：Agent 输入输出契约

按顺序阅读：

1. `src/serviceguard/agents/schemas.py`
2. `tests/test_agents.py` 中所有测试名称，暂不看测试实现

重点：Pydantic Schema、`extra="forbid"`、工具计划、动作提案、政策审查、最终结果。

练习：为“查询订单”和“申请退款”各手写一份 `ResolverPlan` JSON。

验收：能解释为什么工具参数仍要二次验证，JSON 格式正确不等于业务安全。

### 第 12 天：离线网关与 DeepSeek 网关

按顺序阅读 `src/serviceguard/agents/gateway.py`：

1. `ModelCall` 与 `AgentGateway`
2. 动作意图判断函数
3. `heuristic_triage()`
4. `HeuristicGateway`
5. `DeepSeekGateway`
6. `scripts/check_deepseek_connection.py`

重点：依赖倒置、结构化输出、Token 统计、一次有限格式重试、输出上限。

练习：比较离线网关和真实网关为什么可以被同一个编排器使用。

验收：能解释 Protocol、Fake/Stub 的意义，以及为什么测试不应该消耗 API。

### 第 13 天：模型计划到真实工具的桥梁

按顺序阅读：

1. `src/serviceguard/agents/tool_executor.py`
2. `tests/test_agents.py` 中工具白名单、错误参数归一化和可信 ID 绑定测试

断点：`ToolExecutor.execute_calls()`、`execute_proposal()`。

练习：解释为什么模型只负责选择 `get_my_order`，真正的 `order_id` 要从可信请求绑定。

验收：能讲清模型输出、Pydantic 验证、工具白名单、业务授权四层防线。

### 第 14 天：规则模式与单 Agent

阅读 `src/serviceguard/agents/orchestration.py` 的前半部分：

1. `enforce_safety_route()`
2. `normalize_action_proposal()`
3. `_status_from_observations()`
4. `_safe_answer()`
5. `RulesMode`
6. `SingleAgentMode`

断点：两种模式各自的 `run()`。

练习：用同一个“退款多久到账”请求比较规则模式和单 Agent 的调用步骤。

验收：能解释两种模式共享什么、不同在哪里，以及为什么单 Agent 仍不能绕过策略门。

### 第 15 天：LangGraph 多 Agent 与智能混合

继续阅读 `src/serviceguard/agents/orchestration.py`：

1. `MultiAgentState`
2. `AdaptiveMultiAgentMode`
3. `SmartHybridMode`
4. `docs/PHASE_4_LEARNING.md`
5. `docs/PHASE_6_LEARNING.md`

在纸上画出：`START → triage → resolver → [review] → compose → END`。

断点：`triage_node()`、`route_after_resolver()`、`review_node()`、`SmartHybridMode.run()`。

练习：分别预测 FAQ、订单查询、未确认退款、已确认退款会走哪条路径。

验收：能解释为什么最终不是“所有请求都多 Agent”，以及实验如何推动智能混合模式产生。

### 第 16 天：30 题 Agent 评测系统

按顺序阅读：

1. `evaluation/agent_tasks.json`
2. `src/serviceguard/evaluation/agent_modes.py`
3. `scripts/evaluate_agent_modes.py`
4. `tests/test_agent_evaluation.py`
5. `docs/EVALUATION_PLAN.md`

重点：隔离数据库、确定性验证器、多次试验、稳定任务率、费用预检、逐题轨迹。

练习：选择 S004，列出它的状态、工具、证据和审批数量验证条件。

验收：能解释为什么最初 6 题 100% 不可信，以及为什么真实实验中必须保留失败报告。

### 第 17 天：FastAPI 契约和依赖注入

按顺序阅读：

1. `src/serviceguard/api/schemas.py`
2. `src/serviceguard/api/dependencies.py`
3. `src/serviceguard/api/app.py`

重点：请求模型、响应模型、`Depends`、应用生命周期、异常处理、静态文件挂载。

断点：`create_app()` 和 `get_session()`。

练习：从 `AgentChatRequest` 找到 `AgentChatResponse` 中每个重要字段的来源。

验收：能解释 API Schema 与 Agent Schema 为什么不是同一套对象。

### 第 18 天：API 路由和运行持久化

按顺序阅读：

1. `src/serviceguard/api/routes.py`
2. `src/serviceguard/application/agent_service.py`
3. `tests/test_api.py`

断点：`agent_respond()`、`AgentExecutionService.execute()`、`_record_outcome()`。

练习：追踪一条智能混合请求如何保存 `route_request`、工具调用和证据。

验收：能从 HTTP 请求一路讲到数据库运行记录，再讲回 HTTP 响应。

### 第 19 天：本地客服工作台

按顺序阅读：

1. `src/serviceguard/web/routes.py`
2. `src/serviceguard/web/templates/index.html`
3. `src/serviceguard/web/static/styles.css`（先看布局类，不必背全部样式）
4. `src/serviceguard/web/static/app.js`
5. `scripts/run_web.py`
6. `docs/PHASE_5_LEARNING.md`

重点 JavaScript：DOM 查询、事件监听、`fetch`、`async/await`、表单序列化、动态渲染。

练习：点击“智能混合”，提交 FAQ 和退款请求，对照页面网络请求与后端断点。

验收：能解释浏览器页面不是直接调用数据库，而是通过 `/api/...`。

### 第 20 天：完整复盘与面试演练

按顺序阅读：

1. `docs/DECISIONS.md`
2. `docs/OPEN_SOURCE_RESEARCH.md`
3. 所有 `docs/PHASE_*_LEARNING.md`
4. 两份真实 9 题实验报告和 P003 重复报告
5. 再读一次 `README.md`

完成三次端到端讲解：

1. FAQ：为什么走单 Agent，证据怎么来。
2. 跨顾客订单：为什么模型无法越权。
3. 已确认退款：为什么必须进入多 Agent 和人工审批。

最终验收：不看代码，用 8～10 分钟讲清需求、架构、安全、RAG、Agent 对照、失败实验、修复和最终混合调度决策。

## 四、不漏文件的完整阅读顺序

下面是第二遍复习时使用的清单。`__init__.py` 只需理解导出关系，不用花太多时间。

### A. 项目入口

1. `README.md`
2. `pyproject.toml`
3. `.env.example`
4. `src/serviceguard/__init__.py`
5. `src/serviceguard/settings.py`

### B. Domain

6. `src/serviceguard/domain/__init__.py`
7. `src/serviceguard/domain/enums.py`
8. `src/serviceguard/domain/models.py`
9. `src/serviceguard/domain/policy.py`
10. `src/serviceguard/domain/ticket_workflow.py`

### C. Infrastructure

11. `src/serviceguard/infrastructure/__init__.py`
12. `src/serviceguard/infrastructure/database.py`
13. `src/serviceguard/infrastructure/orm.py`
14. `src/serviceguard/infrastructure/repositories.py`
15. `src/serviceguard/infrastructure/seed.py`
16. `migrations/env.py`
17. `migrations/versions/81ee252a8198_initial_schema.py`
18. `migrations/script.py.mako`
19. `scripts/init_demo_db.py`

### D. Application

20. `src/serviceguard/application/__init__.py`
21. `src/serviceguard/application/support_service.py`
22. `src/serviceguard/application/dashboard_service.py`
23. `src/serviceguard/application/tools.py`
24. `src/serviceguard/application/agent_service.py`

### E. Retrieval

25. `src/serviceguard/retrieval/__init__.py`
26. `src/serviceguard/retrieval/models.py`
27. `src/serviceguard/retrieval/loader.py`
28. `src/serviceguard/retrieval/lexical.py`
29. `src/serviceguard/retrieval/dense.py`
30. `src/serviceguard/retrieval/service.py`
31. `src/serviceguard/evaluation/retrieval.py`
32. `scripts/evaluate_retrieval.py`
33. `scripts/evaluate_retrieval_ablation.py`

### F. Agents

34. `src/serviceguard/agents/__init__.py`
35. `src/serviceguard/agents/schemas.py`
36. `src/serviceguard/agents/gateway.py`
37. `src/serviceguard/agents/tool_executor.py`
38. `src/serviceguard/agents/orchestration.py`

### G. Agent Evaluation

39. `src/serviceguard/evaluation/__init__.py`
40. `src/serviceguard/evaluation/agent_modes.py`
41. `scripts/evaluate_agent_modes.py`
42. `scripts/check_deepseek_connection.py`

### H. API

43. `src/serviceguard/api/__init__.py`
44. `src/serviceguard/api/schemas.py`
45. `src/serviceguard/api/dependencies.py`
46. `src/serviceguard/api/routes.py`
47. `src/serviceguard/api/app.py`

### I. Web

48. `src/serviceguard/web/__init__.py`
49. `src/serviceguard/web/routes.py`
50. `src/serviceguard/web/templates/index.html`
51. `src/serviceguard/web/static/styles.css`
52. `src/serviceguard/web/static/app.js`
53. `scripts/run_web.py`

### J. Tests

54. `tests/test_settings.py`
55. `tests/test_domain_models.py`
56. `tests/test_policy.py`
57. `tests/test_ticket_workflow.py`
58. `tests/test_database.py`
59. `tests/test_migrations.py`
60. `tests/test_tools.py`
61. `tests/test_retrieval.py`
62. `tests/test_retrieval_evaluation.py`
63. `tests/test_agents.py`
64. `tests/test_agent_evaluation.py`
65. `tests/test_api.py`

## 五、运行测试的方法

在 PyCharm 中最简单的方式是右键单个测试文件，选择“运行”。不要每天都运行全部测试，先运行当天对应模块。

命令行示例：

```powershell
D:\project\py_project01\.venv\Scripts\python.exe -m unittest tests.test_policy -v
D:\project\py_project01\.venv\Scripts\python.exe -m unittest tests.test_tools -v
D:\project\py_project01\.venv\Scripts\python.exe -m unittest tests.test_agents -v
```

每完成 5 天，再运行一次全部测试：

```powershell
D:\project\py_project01\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

这些测试全部离线，不会调用 DeepSeek，也不会消耗 API 额度。

## 六、学习过程中不要做的事

- 不要一开始研究 LangGraph、SQLAlchemy 或 FastAPI 的框架源码。
- 不要为了“看懂”而逐行抄代码；先画调用关系，再写小实验。
- 不要随便修改 `.env` 或把 API Key 写进笔记和截图。
- 不要只看成功用例；越权、缺确认、伪造证据和失败实验更值得学习。
- 不要背面试答案。每个答案都要能指向一个测试或真实实验报告。

## 七、老师陪练方式

建议你每天告诉我“开始第 N 天”。我会按当天内容带你完成：

1. 先用通俗语言讲概念；
2. 再带你逐段读当天源码；
3. 给你 3～5 道由浅到深的问题；
4. 陪你打断点运行；
5. 最后检查你的总结并纠正误解。

你是初学者，所以你的猜测可以大胆说，但关键结论以代码、测试和运行结果为准。
