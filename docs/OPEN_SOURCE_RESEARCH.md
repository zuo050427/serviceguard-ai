# GitHub 开源项目调研与取舍

调研日期：2026-07-24。以下只借鉴公开设计思想；项目不会复制大型仓库代码，也不会假装原创开源项目已有的能力。

## 1. 对比结果

| 项目 | 有价值的设计 | 本项目采用 | 不采用 | 许可证 |
|---|---|---|---|---|
| [OpenAI Customer Service Agents Demo](https://github.com/openai/openai-cs-agents-demo) | 分诊到专业 Agent、工具调用、输入输出护栏、运行过程可视化 | 分诊/专业处理的交接概念、轨迹页面 | 六个 Agent 全量常驻、Next.js/ChatKit、OpenAI 专属 SDK | MIT |
| [τ³-bench](https://github.com/sierra-research/tau2-bench) | 业务政策、工具、任务、用户模拟和动作级评测分离 | “policy + tools + tasks + verifiers”评测结构；身份验证、变更前确认、禁止编造 | 不引入完整 benchmark、语音和强化学习环境 | MIT |
| [LangGraph](https://github.com/langchain-ai/langgraph) / [LangGraph 101](https://github.com/langchain-ai/langgraph-101) | 显式状态图、持久化、人机中断、工具式 supervisor | 手写 StateGraph、条件路由、预算状态、人工审批中断 | Deep Agents、并行子图和复杂层级 supervisor | MIT |
| [LangGraph Supervisor](https://github.com/langchain-ai/langgraph-supervisor-py) | 多 Agent 上下文与交接方式 | 只参考其上下文控制问题 | 不依赖该封装库；官方已更推荐直接使用工具式 supervisor | MIT |
| [Chatwoot](https://github.com/chatwoot/chatwoot) | 成熟客服产品的会话、联系人、标签、分配、内部备注和自动化概念 | 工单、联系人、分派、内部备注和审计的产品结构 | 不复制 Rails/Vue 大型系统，不做全渠道客服 | MIT |

## 2. 关键结论

### 多 Agent 不是默认路径

开源客服示例常用分诊 Agent 将用户交给专业 Agent，但这只是编排方式，不自动等于效果提升。本项目增加明确的简单任务短路路径，并用单 Agent 作为公平基线。

### 策略与暂停必须分开

LangGraph 的 `interrupt` 负责暂停，不应由 Prompt 单独判断某个动作是否危险。本项目先由确定性策略门输出 `ALLOW / REQUIRE_CONFIRMATION / REQUIRE_HUMAN_APPROVAL / BLOCK`，只有需要人工审批时才暂停工作流。

### 评测必须检查业务状态

τ³-bench 把政策、工具、任务和期望动作分开，这是本项目最重要的借鉴。退款任务是否成功，要检查确认、审批、工具轨迹和数据库状态，而不是让模型评价自己的回答。

### 产品不能只有聊天框

Chatwoot 说明真实客服系统还需要联系人、分派、状态、内部备注和自动化。本项目只实现其中与面试展示最相关的最小闭环。

## 3. 与已有个人项目的关系

- 旧 RAG 项目提供中文混合检索、知识库和检索评测经验；本项目通过适配器复用其能力，不复制旧入口和 Gradio 页面。
- 旧 AgentFlow 已证明固定五 Agent 在三题实验中没有优于可搜索单 Agent。本项目因此采用按复杂度触发的自适应协作，并把公平对照作为验收门槛。

## 4. 许可证与引用策略

- 上述仓库均作为架构与评测参考，在 README 和本文中保留链接。
- 如果后续直接改写任何 MIT 代码片段，将在文件头和 `THIRD_PARTY_NOTICES.md` 中标明来源与许可证。
- 当前第一阶段没有复制这些仓库的源代码。

