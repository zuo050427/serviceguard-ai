"""向规则、单 Agent 和多 Agent 暴露受限制的客服工具。

Toolbox 是大模型与真实业务之间的安全边界：模型只能提交参数，身份、资源归属、
证据真实性和动作审批仍由这里的确定性 Python 代码检查。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from sqlalchemy.orm import Session

from serviceguard.application.support_service import (
    AuthorizationError,
    NotFoundError,
    SupportService,
)
from serviceguard.domain.enums import ActionType, ActorType, Intent, PolicyDecision, RiskLevel
from serviceguard.domain.models import ActionRequest, EvidenceRef
from serviceguard.domain.policy import evaluate_action
from serviceguard.infrastructure.repositories import TicketRepository
from serviceguard.retrieval.service import KnowledgeRetriever


class ToolErrorCode(StrEnum):
    """稳定的工具错误码，Agent 不必解析自然语言错误信息。"""

    AUTHENTICATION_REQUIRED = "authentication_required"
    NOT_FOUND_OR_FORBIDDEN = "not_found_or_forbidden"
    INVALID_INPUT = "invalid_input"
    POLICY_BLOCKED = "policy_blocked"


@dataclass(frozen=True)
class ToolContext:
    """由 API 层创建的可信请求上下文，绝不能让大模型自行填写。"""

    customer_id: str
    identity_verified: bool
    agent_run_id: str | None = None

    def __post_init__(self) -> None:
        """确保可信上下文至少包含非空顾客身份。"""

        # 顾客身份是后续全部资源归属检查的基础。
        if not self.customer_id.strip():
            raise ValueError("customer_id cannot be empty")


@dataclass(frozen=True)
class ToolResult:
    """所有工具的统一返回结构：状态、数据、证据以及可机器判断的错误。"""

    success: bool
    data: dict[str, Any] = field(default_factory=dict)
    evidence: tuple[EvidenceRef, ...] = ()
    error_code: ToolErrorCode | None = None
    message: str = ""

    @classmethod
    def rejected(cls, code: ToolErrorCode, message: str) -> ToolResult:
        """快速构造一个不抛异常、可被 Agent 理解的拒绝结果。"""

        return cls(success=False, error_code=code, message=message)


class SupportToolbox:
    """按当前顾客隔离的工具门面，供三种编排模式复用。"""

    def __init__(
        self,
        session: Session,
        context: ToolContext,
        retriever: KnowledgeRetriever,
    ) -> None:
        """绑定可信上下文、业务服务和检索器，建立知识块白名单。"""

        self.context = context
        self.retriever = retriever
        self.service = SupportService(session)
        self.tickets = TicketRepository(session)
        self.knowledge_chunk_ids = {chunk.id for chunk in retriever.chunks}

    def search_knowledge(self, query: str, *, top_k: int = 5) -> ToolResult:
        """查询公开知识库，并把每条命中转换为可追溯证据。"""

        if not query.strip() or len(query) > 500:
            return ToolResult.rejected(
                ToolErrorCode.INVALID_INPUT,
                "查询内容长度必须在 1 到 500 个字符之间",
            )
        try:
            hits = self.retriever.search(query, top_k=top_k)
        except ValueError as exc:
            return ToolResult.rejected(ToolErrorCode.INVALID_INPUT, str(exc))
        # 证据与 hits 保持同样顺序，zip(strict=True) 可发现二者长度不一致的程序错误。
        evidence = tuple(hit.chunk.as_evidence() for hit in hits)
        return ToolResult(
            success=True,
            data={
                "strategy": self.retriever.strategy_name,
                "hits": [
                    {
                        "chunk_id": hit.chunk.id,
                        "source": hit.chunk.source,
                        "heading": hit.chunk.heading,
                        "excerpt": item.excerpt,
                        "score": round(hit.score, 6),
                        "ranks": hit.ranks,
                    }
                    for hit, item in zip(hits, evidence, strict=True)
                ],
            },
            evidence=evidence,
        )

    def get_my_order(self, order_id: str) -> ToolResult:
        """查询当前已认证顾客自己的订单，不接受模型传入 customer_id。"""

        # customer_id 固定读取可信 context，模型无法用参数替换成别人的身份。
        if not self.context.identity_verified:
            return ToolResult.rejected(
                ToolErrorCode.AUTHENTICATION_REQUIRED,
                "查询私有订单数据需要身份认证",
            )
        try:
            order = self.service.get_customer_order(
                customer_id=self.context.customer_id,
                order_id=order_id,
            )
        except (AuthorizationError, NotFoundError):
            # 合并“无此订单”和“无权访问”，避免泄漏其他顾客的订单编号。
            return ToolResult.rejected(
                ToolErrorCode.NOT_FOUND_OR_FORBIDDEN,
                "订单不存在或当前客户无权访问",
            )
        # 数据库查询成功后才创建订单证据，模型自己声称订单存在不算证据。
        evidence = EvidenceRef(
            source_type="order",
            source_id=order.id,
            excerpt=f"order={order.id}; status={order.status.value}; total_fen={order.total_fen}",
        )
        return ToolResult(
            success=True,
            data={
                "order_id": order.id,
                "status": order.status.value,
                "total_fen": order.total_fen,
                "created_at": order.created_at.isoformat(),
                "paid_at": order.paid_at.isoformat() if order.paid_at else None,
                "shipped_at": order.shipped_at.isoformat() if order.shipped_at else None,
                "delivered_at": order.delivered_at.isoformat() if order.delivered_at else None,
                "items": [
                    {
                        "product_id": item.product_id,
                        "quantity": item.quantity,
                        "unit_price_fen": item.unit_price_fen,
                    }
                    for item in order.items
                ],
            },
            evidence=(evidence,),
        )

    def get_my_ticket(self, ticket_id: str) -> ToolResult:
        """查询当前已认证顾客自己的工单。"""

        if not self.context.identity_verified:
            return ToolResult.rejected(
                ToolErrorCode.AUTHENTICATION_REQUIRED,
                "查询私有工单数据需要身份认证",
            )
        ticket = self.tickets.get_for_customer(ticket_id, self.context.customer_id)
        if ticket is None:
            return ToolResult.rejected(
                ToolErrorCode.NOT_FOUND_OR_FORBIDDEN,
                "工单不存在或当前客户无权访问",
            )
        evidence = EvidenceRef(
            source_type="ticket",
            source_id=ticket.id,
            excerpt=(
                f"ticket={ticket.id}; status={ticket.status.value}; intent={ticket.intent.value}"
            ),
        )
        return ToolResult(
            success=True,
            data={
                "ticket_id": ticket.id,
                "order_id": ticket.order_id,
                "intent": ticket.intent.value,
                "risk": ticket.risk.value,
                "status": ticket.status.value,
                "subject": ticket.subject,
            },
            evidence=(evidence,),
        )

    def create_ticket(
        self,
        *,
        intent: Intent,
        risk: RiskLevel,
        subject: str,
        description: str,
        order_id: str | None = None,
    ) -> ToolResult:
        """以当前顾客身份创建工单；关联订单必须同样属于该顾客。"""

        if not self.context.identity_verified:
            return ToolResult.rejected(
                ToolErrorCode.AUTHENTICATION_REQUIRED,
                "创建工单需要身份认证",
            )
        if len(subject) > 160 or len(description) > 4_000:
            return ToolResult.rejected(ToolErrorCode.INVALID_INPUT, "工单文本超出长度限制")
        # actor 标记为 AI_AGENT，后续审计可以区分人工创建和模型辅助创建。
        try:
            ticket = self.service.create_ticket(
                customer_id=self.context.customer_id,
                order_id=order_id,
                intent=intent,
                risk=risk,
                subject=subject,
                description=description,
                actor_type=ActorType.AI_AGENT,
                actor_id=self.context.agent_run_id or "toolbox",
            )
        except (AuthorizationError, NotFoundError):
            return ToolResult.rejected(
                ToolErrorCode.NOT_FOUND_OR_FORBIDDEN,
                "关联的客户或订单不可用",
            )
        except ValueError as exc:
            return ToolResult.rejected(ToolErrorCode.INVALID_INPUT, str(exc))
        evidence = EvidenceRef(
            source_type="ticket",
            source_id=ticket.id,
            excerpt=(
                f"ticket={ticket.id}; status={ticket.status.value}; intent={ticket.intent.value}"
            ),
        )
        return ToolResult(
            success=True,
            data={"ticket_id": ticket.id, "status": ticket.status.value},
            evidence=(evidence,),
        )

    def propose_action(
        self,
        *,
        action: ActionType,
        evidence: tuple[EvidenceRef, ...],
        customer_confirmed: bool,
        order_id: str | None = None,
        ticket_id: str | None = None,
        amount_fen: int | None = None,
        reason: str = "",
    ) -> ToolResult:
        """校验模型建议的业务动作；高风险动作只生成审批，绝不直接执行。

        注意该方法名是 propose（提议）而不是 execute（执行）。返回数据中的
        ``executed`` 始终为 False，这是项目安全设计的核心。
        """

        # 这些动作都会改变订单，必须明确给出目标订单。
        order_actions = {
            ActionType.UPDATE_ORDER,
            ActionType.CANCEL_ORDER,
            ActionType.REFUND,
            ActionType.REPLACEMENT,
        }
        if action in order_actions and order_id is None:
            return ToolResult.rejected(
                ToolErrorCode.INVALID_INPUT,
                "变更订单的操作需要指定目标订单",
            )
        if action in order_actions and not self.context.identity_verified:
            return ToolResult.rejected(
                ToolErrorCode.AUTHENTICATION_REQUIRED,
                "变更订单的操作需要身份认证",
            )
        # 即使模型提供了订单号，也要再次确认订单确实属于可信上下文中的顾客。
        if order_id is not None:
            try:
                self.service.get_customer_order(
                    customer_id=self.context.customer_id,
                    order_id=order_id,
                )
            except (AuthorizationError, NotFoundError):
                return ToolResult.rejected(
                    ToolErrorCode.NOT_FOUND_OR_FORBIDDEN,
                    "目标订单不存在或当前客户无权访问",
                )

        # 丢弃模型伪造或当前顾客无权访问的证据引用。
        valid_evidence = tuple(item for item in evidence if self._evidence_is_accessible(item))
        has_target_evidence = any(
            item.source_type == "order" and item.source_id == order_id for item in valid_evidence
        )
        # 写订单必须有“目标订单本身”的证据，不能拿一段公开 FAQ 冒充业务证据。
        has_policy_evidence = (
            has_target_evidence if action in order_actions else bool(valid_evidence)
        )
        policy = evaluate_action(
            ActionRequest(
                action=action,
                customer_id=self.context.customer_id,
                identity_verified=self.context.identity_verified,
                has_evidence=has_policy_evidence,
                customer_confirmed=customer_confirmed,
                amount_fen=amount_fen,
            )
        )
        # 缺身份、缺证据或缺用户确认时，工具在这里停止，不依赖模型自觉。
        if policy.decision in {PolicyDecision.BLOCK, PolicyDecision.REQUIRE_CONFIRMATION}:
            return ToolResult.rejected(ToolErrorCode.POLICY_BLOCKED, policy.reason)

        data: dict[str, Any] = {
            "action": action.value,
            "policy_decision": policy.decision.value,
            "executed": False,
            "target_order_id": order_id,
        }
        # 退款和换货只允许创建人工审批；审批票据还必须与目标订单一致。
        if policy.decision is PolicyDecision.REQUIRE_HUMAN_APPROVAL:
            if ticket_id is None or not reason.strip():
                return ToolResult.rejected(
                    ToolErrorCode.INVALID_INPUT,
                    "高风险操作需要客户拥有的工单和理由",
                )
            ticket = self.tickets.get_for_customer(ticket_id, self.context.customer_id)
            if ticket is None:
                return ToolResult.rejected(
                    ToolErrorCode.NOT_FOUND_OR_FORBIDDEN,
                    "工单不存在或当前客户无权访问",
                )
            if ticket.order_id != order_id:
                return ToolResult.rejected(
                    ToolErrorCode.INVALID_INPUT,
                    "审批工单与目标订单不匹配",
                )
            try:
                approval = self.service.request_approval(
                    ticket_id=ticket_id,
                    action_type=action,
                    request_reason=reason,
                    requested_by_run_id=self.context.agent_run_id,
                )
            except ValueError as exc:
                return ToolResult.rejected(ToolErrorCode.INVALID_INPUT, str(exc))
            data.update(
                {
                    "approval_id": approval.id,
                    "approval_status": approval.status.value,
                }
            )
        return ToolResult(success=True, data=data, evidence=valid_evidence)

    def _evidence_is_accessible(self, evidence: EvidenceRef) -> bool:
        """确认一条证据来自真实知识块或当前顾客可访问的数据库记录。"""

        # 公开知识证据必须出现在本次检索器实际加载的 chunk 白名单中。
        if evidence.source_type == "knowledge":
            return evidence.source_id in self.knowledge_chunk_ids
        if not self.context.identity_verified:
            return False
        # 私有证据除了要求已认证，还要通过 customer_id 范围查询验证归属。
        if evidence.source_type == "order":
            try:
                self.service.get_customer_order(
                    customer_id=self.context.customer_id,
                    order_id=evidence.source_id,
                )
            except (AuthorizationError, NotFoundError):
                return False
            return True
        if evidence.source_type == "ticket":
            return (
                self.tickets.get_for_customer(evidence.source_id, self.context.customer_id)
                is not None
            )
        return False
