"""提取和管理少量长期偏好，不保存或推断订单、身份与审批事实。"""

from __future__ import annotations

from sqlalchemy.orm import Session

from serviceguard.agents.schemas import MemoryFact
from serviceguard.application.support_service import AuthorizationError
from serviceguard.domain.enums import MemoryKey
from serviceguard.infrastructure.orm import Conversation, CustomerMemory
from serviceguard.infrastructure.repositories import CustomerMemoryRepository


class MemoryService:
    """长期记忆白名单服务：只处理语言和联系方式偏好。"""

    def __init__(self, session: Session) -> None:
        """绑定当前事务。"""

        self.memories = CustomerMemoryRepository(session)

    def capture_explicit_preferences(
        self,
        *,
        customer_id: str,
        conversation: Conversation,
        message: str,
    ) -> list[CustomerMemory]:
        """只在用户明确表达偏好时写入，普通业务陈述不会成为长期记忆。"""

        if conversation.customer_id != customer_id:
            raise AuthorizationError("不能为其他客户写入长期记忆")
        captured: list[CustomerMemory] = []
        normalized = message.strip().lower()

        if any(marker in normalized for marker in ("请用英文", "以后用英文", "英文回答")):
            captured.append(
                self._save(
                    customer_id=customer_id,
                    conversation=conversation,
                    key=MemoryKey.RESPONSE_LANGUAGE,
                    value="en",
                )
            )
        elif any(marker in normalized for marker in ("请用中文", "以后用中文", "中文回答")):
            captured.append(
                self._save(
                    customer_id=customer_id,
                    conversation=conversation,
                    key=MemoryKey.RESPONSE_LANGUAGE,
                    value="zh-CN",
                )
            )

        if any(marker in normalized for marker in ("邮件联系", "邮箱联系", "发邮件")):
            captured.append(
                self._save(
                    customer_id=customer_id,
                    conversation=conversation,
                    key=MemoryKey.CONTACT_CHANNEL,
                    value="email",
                )
            )
        elif any(marker in normalized for marker in ("电话联系", "打电话", "电话沟通")):
            captured.append(
                self._save(
                    customer_id=customer_id,
                    conversation=conversation,
                    key=MemoryKey.CONTACT_CHANNEL,
                    value="phone",
                )
            )
        return captured

    def facts_for_customer(self, customer_id: str) -> tuple[MemoryFact, ...]:
        """把未过期偏好转换为只读 Agent 上下文。"""

        return tuple(
            MemoryFact(
                key=memory.key.value,
                value=memory.value,
                verified=memory.verified,
                source_conversation_id=memory.source_conversation_id,
            )
            for memory in self.memories.list_active_for_customer(customer_id)
        )

    def list_for_customer(self, customer_id: str) -> list[CustomerMemory]:
        """列出当前顾客未过期的长期偏好。"""

        return self.memories.list_active_for_customer(customer_id)

    def delete(self, *, memory_id: str, customer_id: str) -> None:
        """删除当前顾客自己的偏好，不泄漏其他顾客是否拥有同一编号。"""

        if not self.memories.delete_for_customer(memory_id, customer_id):
            raise AuthorizationError("记忆不存在或当前客户无权删除")

    def _save(
        self,
        *,
        customer_id: str,
        conversation: Conversation,
        key: MemoryKey,
        value: str,
    ) -> CustomerMemory:
        """保存一条明确偏好并记录来源会话。"""

        return self.memories.upsert(
            customer_id=customer_id,
            key=key,
            value=value,
            source_conversation_id=conversation.id,
            verified=True,
        )
