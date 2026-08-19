# 第五阶段学习笔记：FastAPI 与客服工作台

## 1. 为什么不是只有聊天框

真实客服系统除了回答问题，还要管理工单、审批和审计。工作台因此分成四个视图：

1. Agent 请求与回答；
2. 工单状态；
3. 人工审批队列；
4. Agent 运行轨迹。

这让项目展示的不只是“会调用模型”，而是一条可以解释和复查的业务链。

## 2. 页面如何连接 Python

浏览器不直接访问数据库或 DeepSeek。请求路径是：

```text
浏览器 → FastAPI → Application Service → Agent / Repository → SQLite
```

- `api/schemas.py` 定义 HTTP 输入输出；
- `api/routes.py` 只负责协议转换和调用应用服务；
- `application` 负责用例与权限边界；
- `infrastructure` 负责 SQLAlchemy 持久化；
- `web` 只负责界面，不保存 API Key。

## 3. 已实现的 API

| 接口 | 作用 |
|---|---|
| `GET /api/health` | 服务健康检查 |
| `GET /api/dashboard` | 工作台统计 |
| `GET /api/customers` | 虚构客户选项 |
| `GET /api/tickets` | 工单列表与状态筛选 |
| `GET /api/approvals` | 审批队列 |
| `POST /api/approvals/{id}/decision` | 人工批准或拒绝 |
| `POST /api/agent/respond` | 执行一种 Agent 模式并保存运行 |
| `GET /api/runs` | 运行列表 |
| `GET /api/runs/{id}` | 工具和证据详情 |

## 4. 安全边界

- 前端不能直接修改订单状态；
- 退款和换货只会进入审批队列；
- 同一审批不能重复决定；
- 跨客户订单查询仍由仓储层拒绝；
- 动态内容通过 `textContent` 写入页面，避免把模型文本当 HTML 执行；
- `.env` 和 DeepSeek Key 从不发送给浏览器。

当前界面是本地内部工作台演示，没有实现生产级登录。页面中的“身份已验证”表示客服人员已通过上游流程完成核验；正式上线必须接入 SSO、RBAC 和真实身份服务，不能让公开用户自行勾选。

## 5. 为什么共享内存 SQLite 连接

FastAPI 的测试客户端会跨线程执行应用。普通 SQLite 内存数据库可能为不同线程创建不同连接，导致某个线程看不到表。`StaticPool` 让测试共享同一连接，测试无需生成临时数据库文件，也减少 Windows 权限问题。

## 6. 验收结果

- 6 个 API/页面集成测试通过；
- 确认后的退款会进入可见的人工审批队列；
- 重复审批被拒绝；
- 跨客户订单查询被拦截；
- Agent 工具调用和证据能通过运行详情读取；
- 工作台 HTML、CSS 和 JavaScript 静态资源均可访问；
- 全项目 62 个测试通过，Ruff 检查和格式检查通过。

## 7. 初学者启动方式

在 PyCharm 中右键运行 `scripts/run_web.py`，然后访问 `http://127.0.0.1:8000`。默认使用规则模式，不会产生模型费用。主动选择单 Agent 或自适应多 Agent 才可能调用 DeepSeek。
