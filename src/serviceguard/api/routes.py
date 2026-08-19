"""客服工作台 JSON API：只负责 HTTP 转换，业务逻辑委托给 Service。"""

from __future__ import annotations

from dataclasses import replace
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from serviceguard.agents.gateway import DeepSeekGateway, HeuristicGateway
from serviceguard.agents.orchestration import (
    AdaptiveMultiAgentMode,
    RulesMode,
    SingleAgentMode,
    SmartHybridMode,
)
from serviceguard.agents.schemas import AgentRequest
from serviceguard.api.dependencies import (
    get_customer_principal,
    get_reviewer_principal,
    get_session,
)
from serviceguard.api.schemas import (
    AgentChatRequest,
    AgentChatResponse,
    ApprovalDecisionRequest,
    ApprovalView,
    ConversationView,
    CustomerView,
    DashboardSummary,
    DemoLoginRequest,
    MemoryView,
    ReviewerLoginRequest,
    ReviewerSessionView,
    RunDetailView,
    RunView,
    SessionView,
    TicketView,
    approval_views,
    customer_views,
    ticket_views,
)
from serviceguard.application.agent_service import AgentExecutionService
from serviceguard.application.conversation_service import ConversationService
from serviceguard.application.dashboard_service import DashboardService
from serviceguard.application.memory_service import MemoryService
from serviceguard.application.session_service import (
    CustomerPrincipal,
    DemoSessionService,
    InvalidSessionError,
    ReviewerPrincipal,
)
from serviceguard.application.support_service import SupportService
from serviceguard.application.tools import SupportToolbox, ToolContext
from serviceguard.domain.enums import AgentMode, ApprovalStatus, TicketStatus
from serviceguard.infrastructure.repositories import CustomerRepository

# 所有接口统一挂在 /api，前端静态页面则由 web.router 处理。
router = APIRouter(prefix="/api")
SessionDep = Annotated[Session, Depends(get_session)]
PrincipalDep = Annotated[CustomerPrincipal, Depends(get_customer_principal)]
ReviewerDep = Annotated[ReviewerPrincipal, Depends(get_reviewer_principal)]


@router.get("/health")
def health() -> dict[str, str]:
    """最小健康检查，不访问数据库或大模型。"""

    return {"status": "ok"}


@router.get("/dashboard", response_model=DashboardSummary)
def dashboard(request: Request, session: SessionDep) -> DashboardSummary:
    """聚合工作台数量统计以及当前 LLM 配置。"""

    service = DashboardService(session)
    return DashboardSummary(
        customers=len(service.list_customers()),
        tickets=len(service.list_tickets()),
        pending_approvals=len(service.list_approvals(status=ApprovalStatus.PENDING)),
        runs=len(service.list_runs()),
        llm_enabled=request.app.state.settings.llm_enabled,
        default_mode=request.app.state.settings.agent_mode,
    )


@router.get("/customers", response_model=list[CustomerView])
def customers(session: SessionDep) -> list[CustomerView]:
    """返回可用于演示的顾客列表。"""

    return customer_views(DashboardService(session).list_customers())


@router.post("/session", response_model=SessionView)
def create_demo_session(
    payload: DemoLoginRequest,
    request: Request,
    session: SessionDep,
) -> SessionView:
    """用本地演示访问码换取签名短期令牌，聊天接口不再信任正文身份。"""

    if CustomerRepository(session).get(payload.customer_id) is None:
        raise HTTPException(status_code=401, detail="客户或演示访问码错误")
    settings = request.app.state.settings
    service = DemoSessionService(
        secret=settings.session_secret,
        access_code=settings.demo_access_code,
        reviewer_access_code=settings.reviewer_access_code,
        max_age_seconds=settings.session_max_age_seconds,
    )
    try:
        token = service.issue(
            customer_id=payload.customer_id,
            access_code=payload.access_code,
        )
    except InvalidSessionError as exc:
        raise HTTPException(status_code=401, detail="客户或演示访问码错误") from exc
    return SessionView(access_token=token, customer_id=payload.customer_id)


@router.post("/reviewer-session", response_model=ReviewerSessionView)
def create_reviewer_session(
    payload: ReviewerLoginRequest,
    request: Request,
) -> ReviewerSessionView:
    """用独立审核访问码换取 reviewer 角色令牌。"""

    settings = request.app.state.settings
    service = DemoSessionService(
        secret=settings.session_secret,
        access_code=settings.demo_access_code,
        reviewer_access_code=settings.reviewer_access_code,
        max_age_seconds=settings.session_max_age_seconds,
    )
    reviewer_id = "demo-human-reviewer"
    try:
        token = service.issue_reviewer(
            reviewer_id=reviewer_id,
            access_code=payload.access_code,
        )
    except InvalidSessionError as exc:
        raise HTTPException(status_code=401, detail="人工审核访问码错误") from exc
    return ReviewerSessionView(access_token=token, reviewer_id=reviewer_id)


@router.get("/tickets", response_model=list[TicketView])
def tickets(
    session: SessionDep,
    status: TicketStatus | None = None,
) -> list[TicketView]:
    """返回工单列表，可用查询参数 status 过滤。"""

    return ticket_views(DashboardService(session).list_tickets(status=status))


@router.get("/approvals", response_model=list[ApprovalView])
def approvals(
    session: SessionDep,
    status: ApprovalStatus | None = None,
) -> list[ApprovalView]:
    """返回人工审批队列，可按状态过滤。"""

    return approval_views(DashboardService(session).list_approvals(status=status))


@router.post("/approvals/{approval_id}/decision", response_model=ApprovalView)
def decide_approval(
    approval_id: str,
    payload: ApprovalDecisionRequest,
    reviewer: ReviewerDep,
    session: SessionDep,
) -> ApprovalView:
    """接收人工审批决定，业务服务会同时更新工单并记录审计。"""

    approval = SupportService(session).review_approval(
        approval_id=approval_id,
        approved=payload.approved,
        reviewer_id=reviewer.reviewer_id,
        review_reason=payload.review_reason,
    )
    return ApprovalView.model_validate(approval)


@router.get("/runs", response_model=list[RunView])
def runs(session: SessionDep) -> list[RunView]:
    """列出 Agent 运行摘要。"""

    return [RunView.from_record(item) for item in DashboardService(session).list_runs()]


@router.get("/runs/{run_id}", response_model=RunDetailView)
def run_detail(run_id: str, session: SessionDep) -> RunDetailView:
    """返回指定运行的工具轨迹和证据。"""

    return RunDetailView.from_record(DashboardService(session).get_run(run_id))


@router.get("/conversations/{conversation_id}", response_model=ConversationView)
def conversation_detail(
    conversation_id: str,
    principal: PrincipalDep,
    session: SessionDep,
) -> ConversationView:
    """只向已验证顾客返回自己的完整会话记录。"""

    record = ConversationService(session).get(
        conversation_id=conversation_id,
        customer_id=principal.customer_id,
    )
    return ConversationView.from_record(record)


@router.post("/conversations/{conversation_id}/close", response_model=ConversationView)
def close_conversation(
    conversation_id: str,
    principal: PrincipalDep,
    session: SessionDep,
) -> ConversationView:
    """关闭当前顾客自己的会话；关闭后必须开始新会话。"""

    record = ConversationService(session).close(
        conversation_id=conversation_id,
        customer_id=principal.customer_id,
    )
    return ConversationView.from_record(record)


@router.get("/memories", response_model=list[MemoryView])
def memories(principal: PrincipalDep, session: SessionDep) -> list[MemoryView]:
    """列出当前顾客可查看、可删除的结构化长期偏好。"""

    records = MemoryService(session).list_for_customer(principal.customer_id)
    return [MemoryView.from_record(item) for item in records]


@router.delete("/memories/{memory_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_memory(
    memory_id: str,
    principal: PrincipalDep,
    session: SessionDep,
) -> Response:
    """删除当前顾客自己的偏好记忆。"""

    MemoryService(session).delete(
        memory_id=memory_id,
        customer_id=principal.customer_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/agent/respond", response_model=AgentChatResponse)
def agent_respond(
    payload: AgentChatRequest,
    request: Request,
    principal: PrincipalDep,
    session: SessionDep,
) -> AgentChatResponse:
    """组装可信上下文、选择编排模式、执行并持久化一次 Agent 请求。"""

    settings = request.app.state.settings
    conversation_service = ConversationService(session)
    conversation = conversation_service.open(
        customer_id=principal.customer_id,
        conversation_id=payload.conversation_id,
        ticket_id=payload.ticket_id,
    )
    history = conversation_service.recent_history(conversation)
    conversation_service.record_user_message(
        conversation,
        customer_id=principal.customer_id,
        content=payload.message,
    )
    memory_service = MemoryService(session)
    memory_service.capture_explicit_preferences(
        customer_id=principal.customer_id,
        conversation=conversation,
        message=payload.message,
    )
    memory_facts = memory_service.facts_for_customer(principal.customer_id)
    agent_request = AgentRequest(
        customer_id=principal.customer_id,
        message=payload.message,
        identity_verified=principal.identity_verified,
        customer_confirmed=payload.customer_confirmed,
        order_id=payload.order_id,
        ticket_id=payload.ticket_id,
        conversation_id=conversation.id,
        history=history,
        memories=memory_facts,
    )
    # customer_id 和 identity_verified 只从签名会话绑定到 ToolContext。
    toolbox = SupportToolbox(
        session,
        ToolContext(
            customer_id=principal.customer_id,
            identity_verified=principal.identity_verified,
        ),
        request.app.state.retriever,
    )
    # 规则模式永远不创建在线 gateway，即使 .env 已开启 LLM 也不会产生费用。
    if payload.mode is AgentMode.RULES:
        runner = RulesMode()
        model = "offline-rules"
    else:
        # 其他模式根据总开关选择 DeepSeek 或完全离线的启发式替身。
        gateway = (
            DeepSeekGateway(
                api_key=settings.deepseek_api_key,
                model=settings.deepseek_model,
                base_url=settings.deepseek_base_url,
                thinking_enabled=False,
            )
            if settings.llm_enabled
            else HeuristicGateway()
        )
        # 枚举已经限制输入，因此最后的 else 只可能是 smart_hybrid。
        if payload.mode is AgentMode.SINGLE_AGENT:
            runner = SingleAgentMode(gateway)
        elif payload.mode is AgentMode.ADAPTIVE_MULTI_AGENT:
            runner = AdaptiveMultiAgentMode(gateway)
        else:
            runner = SmartHybridMode(gateway)
        model = settings.deepseek_model if settings.llm_enabled else "offline-heuristic"

    # 执行服务负责把运行、工具轨迹和证据一起写入当前事务。
    run, outcome = AgentExecutionService(session).execute(
        request=agent_request,
        toolbox=toolbox,
        runner=runner,
        mode=payload.mode,
        model=model,
        ticket_id=payload.ticket_id,
    )
    outcome = replace(
        outcome,
        metadata={**outcome.metadata, "memory_count": len(memory_facts)},
    )
    conversation_service.record_agent_message(
        conversation,
        content=outcome.answer,
        run=run,
    )
    return AgentChatResponse.from_outcome(
        run,
        outcome,
        conversation_id=conversation.id,
    )
