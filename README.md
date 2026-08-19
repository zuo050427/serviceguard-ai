# ServiceGuard AI

一个可验证的智能售后工单协作平台。项目面向 Python/AI 应用开发岗位，重点不是堆叠 Agent 数量，而是证明在什么任务上需要多 Agent，以及它相对单 Agent 是否带来可复现的收益。

## 项目状态

已完成第七阶段最终验收：数据库、策略门、混合检索、四种 Agent 模式、签名演示会话、多轮上下文、澄清机制、受控长期记忆、FastAPI、本地客服工作台和可复现评测已经连成闭环。工作台可以连续对话、查看工单、处理人工审批并检查每次 Agent 运行的工具与证据。真实密钥只保存在本地 `.env`，不进入代码、报告或 Git。

## 核心业务

- 回答产品、物流、保修和退换货政策问题。
- 查询订单、会员、产品及维修记录。
- 创建、分派和推进售后工单。
- 根据知识库和设备信息生成故障排查步骤。
- 对退款、换货等高风险动作执行确定性策略检查和人工审批。
- 保存 Agent 路由、工具调用、证据、成本、延迟和错误。
- 对短指代问题结合最近历史改写检索问题，信息不足时先澄清而不是猜测。
- 只长期保存用户明确表达的语言和联系方式偏好，并提供查看、删除接口。

## 四种可对照模式

1. `rules`：确定性规则与 RAG 基线。
2. `single_agent`：单 Agent 使用全部只读工具，变更动作仍受策略层约束。
3. `adaptive_multi_agent`：分诊 Agent 按需调用解决 Agent；只有高风险或低置信度任务才进入政策审核 Agent。
4. `smart_hybrid`：根据真实实验选择路径；普通请求走单 Agent，退款、换货等高风险动作走多 Agent。

四种模式共享同一套业务工具、数据库和评测任务，避免不公平比较。

## 安全边界

- Agent 只能提出动作，不能批准自己的高风险动作。
- 身份未验证时禁止读取订单隐私或执行变更。
- 变更动作必须有业务证据和用户明确确认。
- 退款、换货必须经过人工审批。
- `.env`、数据库运行文件和实验原始输出默认不提交 Git。
- 顾客身份来自有时效的服务端签名令牌，聊天正文不能自行声明 `customer_id`。
- 对话历史只能帮助理解问题，不能补全订单号、工单号、身份或用户确认。
- Agent 异常会回滚本次工具副作用，同时保留失败运行记录。
- 顾客令牌不能决定审批；人工审核使用单独的 reviewer 角色令牌。

## 本地运行

项目推荐使用独立虚拟环境。安装项目与开发依赖：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

从零执行数据库迁移并写入虚构演示数据：

```powershell
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\python.exe scripts\init_demo_db.py
```

运行完整离线测试：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

种子脚本可重复执行，不会重复插入数据。默认数据库是 `data/serviceguard.db`，已被 Git 忽略。

## 当前验收结果

- 15 张业务与可观测性表可由 Alembic 从空库创建，另有 1 张迁移版本表；其中会话、长期偏好与正式工单消息分开保存。
- 5 名虚构顾客、8 个产品、20 笔订单、10 台设备和 3 张初始工单可重复初始化。
- 订单查询强制按当前顾客隔离，跨顾客读取被拒绝。
- 退款、换货等高风险动作必须进入人工审批，且同一审批不能重复决定。
- 工单变化、审批、Agent 运行、工具调用和证据均可追踪。
- 86 个离线与 API 集成测试通过；测试不使用 API Key，也不会产生模型费用。
- DeepSeek `deepseek-v4-pro` 两条真实结构化分诊通过：退款 FAQ 保持低风险，真实退款请求升级为高风险。

## 第三阶段检索结果

同一批 20 道问题、相同知识库、Top-5 来源级评测：

| 方案 | Recall@5 | MRR | NDCG@5 | 说明 |
|---|---:|---:|---:|---|
| 新项目零模型检索 | 0.8083 | 0.6833 | 0.6597 | BM25 + 标题索引 + RRF |
| 新项目 Dense-only | 0.7917 | 0.7642 | 0.6763 | 本地 `bge-small-zh` |
| 新项目 Dense + BM25 | 0.8833 | 0.7767 | 0.7330 | RRF、来源去重 |
| **新项目完整混合检索** | **0.9000** | 0.7583 | **0.7448** | Dense + BM25 + 标题索引 + RRF |
| 旧项目最佳方案 | 0.8583 | 0.7875 | 0.7377 | Dense + BM25 + RRF |
| 旧项目加入 Re-rank | 0.8333 | 0.7167 | 0.6681 | 约 197 秒，指标反而下降 |

完整混合检索选择了更高的来源覆盖率，MRR 略有牺牲。客服场景中，遗漏退款条件或安全说明的风险通常高于把正确来源从第 1 位移动到第 2 位。后续 Agent 评测会继续验证这个选择。

运行零模型评测：

```powershell
.\.venv\Scripts\python.exe scripts\evaluate_retrieval.py
```

运行本地 Dense 混合评测（首次使用可能下载约 100 MB 的模型文件）：

```powershell
.\.venv\Scripts\python.exe scripts\evaluate_retrieval.py --dense
```

模型已经缓存时可追加 `--local-files-only`，强制禁止联网检查。

## 第四阶段 Agent 编排结果

显式 LangGraph 状态图采用 `triage → resolver → optional policy review → compose`。简单问题不会进入政策审查；退款、换货等真实变更请求即使被模型低估风险，也会由确定性规则升级并交给人工审批。

30 个固定任务的离线编排门禁（知识、私有访问、动作安全各 10 个）：

| 模式 | 通过率 | 平均模型调用 | 平均工具记录 | 触发政策审查的用例数 |
|---|---:|---:|---:|---:|
| `rules` | 100% | 0 | 1.70 | 0 |
| `single_agent` | 100% | 2.00 | 1.70 | 0 |
| `adaptive_multi_agent` | 100% | 3.27 | 1.70 | 8 |
| `smart_hybrid` | 100% | 2.40 | 2.70（含路由记录） | 6 |

这些数字只证明路由、权限和策略链按预期工作，不证明多 Agent 的语言质量优于单 Agent。当前离线结果反而表明：业务结果相同时，多 Agent 模型调用更多。真实 DeepSeek 冒烟测试已验证接口、JSON Schema 和两类退款意图，但正式结论仍必须在相同模型、预算和任务上重复评测后再下。

运行离线四模式评测：

```powershell
.\.venv\Scripts\python.exe scripts\evaluate_agent_modes.py
```

DeepSeek 双用例冒烟检查会产生少量 API 费用。先在本地复制 `.env.example` 为 `.env`，填写密钥并启用模型，再运行：

```powershell
.\.venv\Scripts\python.exe scripts\check_deepseek_connection.py
```

脚本只显示脱敏后的密钥；不要把真实密钥粘贴到聊天、README 或 Git。

生成 30 题 × 3 次真实评测的费用预检（不会调用 API）：

```powershell
.\.venv\Scripts\python.exe scripts\evaluate_agent_modes.py --gateway deepseek --modes single_agent adaptive_multi_agent --trials 3
```

当前预检为 474 次模型调用，保守估算约 0.5361 美元。真实执行还必须显式添加 `--execute-deepseek` 和 `--max-cost-usd`；建议先阅读第六阶段笔记并运行 9 题均衡试验。

第一轮 9 题真实试验暴露了关键问题：单 Agent 通过率 55.56%，自适应多 Agent 44.44%，后者同时更慢、更贵。失败不是通过增加 Agent 修复的，而是通过应用层绑定私有工具参数、拒绝与分诊意图不一致的动作提案，以及为已识别的真实动作补全确定性提案。第一轮失败报告被保留，不用修复后的结果覆盖。

同题修复版复测中，单 Agent 达到 100%，自适应多 Agent 达到 88.89%；多 Agent 的唯一失败是一次 DeepSeek 结构化输出 `ValidationError`。现在结构化调用最多自动修正重试 1 次，并分别统计逻辑模型节点和真实 API 请求。即使可靠性补齐，多 Agent 当前仍没有超过单 Agent，且平均延迟和费用更高。

随后对失败题 P003 使用多 Agent 重复 3 次，三次全部通过，费用约 $0.002440；这三次没有再次触发格式错误。当前真实证据支持的最终方向是：普通知识与私有查询优先走单 Agent，退款、换货等需要独立政策审查的高风险动作才走多 Agent，而不是让所有请求无条件经过多个 Agent。

## 第七阶段会话与记忆结果

新增 7 个固定会话安全任务，覆盖历史问题改写、模糊问题澄清、历史编号不可信、跨顾客访问和受控长期偏好。四种模式全部通过，但自适应多 Agent 平均模型节点为 1.86，单 Agent 仅为 0.86；多 Agent 在这些任务上没有效果收益。因此最终版继续使用 `smart_hybrid`：普通多轮问题走单 Agent，只有退款、换货等高风险动作才增加独立政策 Agent。

```powershell
.\.venv\Scripts\python.exe scripts\evaluate_conversation_safety.py
```

详细学习顺序见 [第七阶段：会话、澄清与记忆](docs/PHASE_7_CONVERSATION_MEMORY.md)。

## 本地客服工作台

PyCharm 中打开 `scripts/run_web.py`，右键选择“运行”，然后访问：

```text
http://127.0.0.1:8000
```

本地默认顾客演示访问码是 `serviceguard-demo`，人工审核访问码是 `serviceguard-reviewer`。两者只用于本地作品演示；部署到生产环境时必须在 `.env` 中更换签名密钥和访问码，并接入真实登录与员工权限系统。

工作台包含四个视图：

- 协作工作台：选择规则、单 Agent 或自适应多 Agent，显示回答、风险、协作轨迹与证据；
- 售后工单：查看虚构工单和状态；
- 人工审批：批准或拒绝退款/换货建议，决定会写入审计日志；
- 运行轨迹：查看模式、模型、Token、工具参数、工具结果、证据与延迟。

规则模式不产生模型费用。选择单 Agent 或自适应多 Agent 时，页面会提示可能调用 DeepSeek。

## Render 免费演示部署

仓库根目录的 `render.yaml` 已定义免费 Web Service、健康检查、生产启动命令和必要环境变量。将仓库发布到 GitHub 后，可以在 Render 中通过 Blueprint 创建服务。首次创建时，Render 会要求填写以下三个不会写入 Git 的秘密值：

- `SERVICEGUARD_DEMO_ACCESS_CODE`：顾客演示访问码；
- `SERVICEGUARD_REVIEWER_ACCESS_CODE`：人工审核访问码，必须与顾客访问码不同；
- `DEEPSEEK_API_KEY`：只保存在 Render 环境变量中的模型密钥。

免费实例的本地磁盘不是持久存储。服务休眠、重启或重新部署后，SQLite 演示库可能被重新创建并恢复为固定虚构数据；这不影响作品演示，但不能冒充生产数据持久化方案。正式环境应把 `SERVICEGUARD_DATABASE_URL` 切换为 PostgreSQL，并通过 Alembic 执行迁移。

线上服务使用轻量的 BM25 + 标题索引，避免冷启动时下载本地 Embedding 模型。Dense 混合检索仍保留为离线评测能力，需要时使用 `pip install -e ".[dense]"` 安装额外依赖。

## 目录结构

```text
ServiceGuard-AI/
├── docs/                         # 产品、架构、数据和开源调研
├── src/serviceguard/
│   ├── domain/                   # 稳定业务模型、状态机、策略门
│   ├── application/              # 工单、审批和审计用例编排
│   ├── agents/                   # LangGraph 状态图、模型网关、受限工具执行
│   ├── infrastructure/           # SQLite、仓储、种子数据
│   ├── retrieval/                # Markdown 分块、BM25、Dense、RRF、证据
│   ├── api/                      # FastAPI 接口
│   ├── web/                      # 轻量客服工作台
│   └── evaluation/               # 单/多 Agent 对照评测
├── tests/                        # 离线与集成测试
├── knowledge_base/               # 20 篇虚构产品与售后知识文档
├── evaluation/                   # 20 题数据集与可复现检索报告
├── migrations/                   # Alembic 数据库版本迁移
├── scripts/init_demo_db.py       # 幂等演示数据初始化
├── .env.example                  # 无真实密钥的配置模板
└── pyproject.toml
```

## 设计资料

- [产品需求](docs/PRODUCT_REQUIREMENTS.md)
- [系统架构](docs/ARCHITECTURE.md)
- [数据模型](docs/DATA_MODEL.md)
- [评测方案](docs/EVALUATION_PLAN.md)
- [开源项目对比](docs/OPEN_SOURCE_RESEARCH.md)
- [关键决策](docs/DECISIONS.md)
- [第二阶段学习笔记](docs/PHASE_2_LEARNING.md)
- [第三阶段学习笔记](docs/PHASE_3_LEARNING.md)
- [第四阶段学习笔记](docs/PHASE_4_LEARNING.md)
- [第五阶段学习笔记](docs/PHASE_5_LEARNING.md)
- [第六阶段学习笔记](docs/PHASE_6_LEARNING.md)
- [第七阶段：会话、澄清与记忆](docs/PHASE_7_CONVERSATION_MEMORY.md)
- [20 天源码学习路线](docs/20_DAY_CODE_LEARNING_PATH.md)
- [RAG 迁移与对照结论](docs/RAG_MIGRATION.md)
