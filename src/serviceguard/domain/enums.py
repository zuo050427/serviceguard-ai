"""项目共享的业务枚举。

API、数据库和 Agent 都引用同一组枚举，避免各层使用不同字符串造成判断错误。
``StrEnum`` 既能像枚举一样限制取值，也能方便地序列化为 JSON 字符串。
"""

from enum import StrEnum


class AgentMode(StrEnum):
    """一次请求可以选择的四种执行模式。"""

    RULES = "rules"
    SINGLE_AGENT = "single_agent"
    ADAPTIVE_MULTI_AGENT = "adaptive_multi_agent"
    SMART_HYBRID = "smart_hybrid"


class Intent(StrEnum):
    """系统能够识别的用户意图。"""

    FAQ = "faq"  # 用户常见问题
    ORDER_STATUS = "order_status"  # 订单状态查询
    WARRANTY = "warranty"  # 保修
    TROUBLESHOOT = "troubleshoot"  # 故障
    CREATE_TICKET = "create_ticket"  # 创建工作单
    CANCEL_ORDER = "cancel_order"  # 取消订单
    REFUND = "refund"  # 退款
    REPLACEMENT = "replacement"  # 换货
    HUMAN_HELP = "human_help"  # 转人工
    OUT_OF_SCOPE = "out_of_scope"  # 超出范围


class RiskLevel(StrEnum):
    """Agent 对请求风险的分级。"""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class TicketStatus(StrEnum):
    """售后工单生命周期中的状态。"""

    NEW = "new"
    TRIAGED = "triaged"  # 以分类
    IN_PROGRESS = "in_progress"  # 处理中
    WAITING_APPROVAL = "waiting_approval"  # 等待审批
    ESCALATED = "escalated"  # 已升级
    RESOLVED = "resolved"  # 已解决
    CLOSED = "closed"  # 已关闭


class ConversationStatus(StrEnum):
    """顾客会话自身的生命周期；它与一次 Agent 运行状态相互独立。"""

    ACTIVE = "active"
    CLOSED = "closed"


class MemoryKey(StrEnum):
    """第一版允许长期保存的用户偏好白名单。"""

    RESPONSE_LANGUAGE = "response_language"
    CONTACT_CHANNEL = "contact_channel"


class OrderStatus(StrEnum):
    """订单可能处于的状态。"""

    PENDING = "pending"  # 待支付
    PAID = "paid"  # 已支付
    SHIPPED = "shipped"  # 已发货
    DELIVERED = "delivered"  # 已送达
    CANCELLED = "cancelled"  # 已取消
    REFUNDED = "refunded"  # 已退款


class ApprovalStatus(StrEnum):
    """人工审批的处理结果。"""

    PENDING = "pending"  # 待审批
    APPROVED = "approved"  # 已通过
    REJECTED = "rejected"  # 已拒绝


class ActorType(StrEnum):
    """审计日志中操作发起者的类型。"""

    CUSTOMER = "customer"  # 客户
    HUMAN_AGENT = "human_agent"  # 人工客服
    AI_AGENT = "ai_agent"
    SYSTEM = "system"  # 系统


class RunStatus(StrEnum):
    """一次 Agent 运行的最终状态。"""

    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    BUDGET_STOPPED = "budget_stopped"  # 预算耗尽


class ToolCallStatus(StrEnum):
    """一次工具调用的执行状态。"""

    PENDING = "pending"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    REJECTED = "rejected"  # 策略不通过


class ActionType(StrEnum):
    """Agent 可以建议或执行的业务动作。"""

    ANSWER = "answer"
    QUERY_ORDER = "query_order"  # 查询订单
    QUERY_WARRANTY = "query_warranty"  # 查询保修
    CREATE_TICKET = "create_ticket"  # 创建工单
    UPDATE_ORDER = "update_order"  # 跟新订单
    CANCEL_ORDER = "cancel_order"  # 取消订单
    REFUND = "refund"  # 退款
    REPLACEMENT = "replacement"  # 换货
    ESCALATE = "escalate"  # 升级转人工


class PolicyDecision(StrEnum):
    """确定性安全策略可能给出的决定。"""

    ALLOW = "allow"
    REQUIRE_CONFIRMATION = "require_confirmation"  # 需要用户审批
    REQUIRE_HUMAN_APPROVAL = "require_human_approval"  # 需要人工审批
    BLOCK = "block"  # 直接拦截
