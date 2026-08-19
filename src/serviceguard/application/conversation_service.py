"""组合会话仓储，向 API 提供多轮消息用例和安全历史窗口。"""

from __future__ import annotations

from sqlalchemy.orm import Session

from serviceguard.agents.schemas import ConversationTurn
from serviceguard.application.support_service import AuthorizationError, NotFoundError
from serviceguard.domain.enums import ActorType, ConversationStatus
from serviceguard.infrastructure.orm import AgentRun, Conversation, ConversationMessage
from serviceguard.infrastructure.repositories import (
    ConversationRepository,
    CustomerRepository,
    TicketRepository,
)


class ConversationService:
    """负责打开、读取和记录当前顾客的会话。"""

    def __init__(self, session: Session) -> None:
        """让顾客检查和会话写入共享同一个事务。"""

        self.customers = CustomerRepository(session)
        self.conversations = ConversationRepository(session)
        self.tickets = TicketRepository(session)

    def open(
        self,
        *,
        customer_id: str,
        conversation_id: str | None = None,
        ticket_id: str | None = None,
    ) -> Conversation:
        """没有编号时创建会话，有编号时只允许当前顾客继续自己的未关闭会话。"""

        if self.customers.get(customer_id) is None:
            raise NotFoundError("客户不存在")
        if ticket_id is not None and self.tickets.get_for_customer(ticket_id, customer_id) is None:
            raise AuthorizationError("工单不存在或当前客户无权关联")
        if conversation_id is None:
            return self.conversations.create(customer_id=customer_id, ticket_id=ticket_id)

        conversation = self.conversations.get_for_customer(conversation_id, customer_id)
        if conversation is None:
            raise AuthorizationError("会话不存在或当前客户无权访问")
        if conversation.status is ConversationStatus.CLOSED:
            raise ValueError("会话已经关闭，请开始一个新会话")
        if ticket_id is not None:
            if conversation.ticket_id is None:
                self.conversations.attach_ticket(conversation, ticket_id=ticket_id)
            elif conversation.ticket_id != ticket_id:
                raise ValueError("当前会话已经关联其他工单")
        return conversation

    def get(self, *, conversation_id: str, customer_id: str) -> Conversation:
        """读取当前顾客自己的会话，统一隐藏其他顾客的会话是否存在。"""

        conversation = self.conversations.get_for_customer(conversation_id, customer_id)
        if conversation is None:
            raise AuthorizationError("会话不存在或当前客户无权访问")
        return conversation

    def recent_history(
        self,
        conversation: Conversation,
        *,
        limit: int = 8,
    ) -> tuple[ConversationTurn, ...]:
        """返回最近的顾客和客服消息；内部系统状态不会进入模型上下文。"""

        if limit < 1 or limit > 12:
            raise ValueError("history limit must be between 1 and 12")
        visible = [
            message
            for message in conversation.messages
            if message.sender_type
            in {ActorType.CUSTOMER, ActorType.AI_AGENT, ActorType.HUMAN_AGENT}
        ][-limit:]
        return tuple(
            ConversationTurn(
                role=("user" if message.sender_type is ActorType.CUSTOMER else "assistant"),
                content=message.content[:1_000],
                sequence_no=message.sequence_no,
            )
            for message in visible
        )

    def record_user_message(
        self,
        conversation: Conversation,
        *,
        customer_id: str,
        content: str,
    ) -> ConversationMessage:
        """记录当前顾客的原始消息，不把查询改写文本覆盖到聊天记录。"""

        if conversation.customer_id != customer_id:
            raise AuthorizationError("不能向其他客户的会话写入消息")
        return self.conversations.append_message(
            conversation,
            sender_type=ActorType.CUSTOMER,
            sender_id=customer_id,
            content=content,
        )

    def record_agent_message(
        self,
        conversation: Conversation,
        *,
        content: str,
        run: AgentRun,
    ) -> ConversationMessage:
        """保存最终展示给顾客的回答，并关联生成回答的 Agent 运行。"""

        return self.conversations.append_message(
            conversation,
            sender_type=ActorType.AI_AGENT,
            sender_id="serviceguard-agent",
            content=content,
            run_id=run.id,
        )

    def close(self, *, conversation_id: str, customer_id: str) -> Conversation:
        """只允许顾客关闭自己的会话。"""

        conversation = self.conversations.get_for_customer(conversation_id, customer_id)
        if conversation is None:
            raise AuthorizationError("会话不存在或当前客户无权访问")
        self.conversations.close(conversation)
        return conversation
