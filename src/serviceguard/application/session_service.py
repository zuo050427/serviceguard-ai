"""签发和验证本地演示会话，让身份不再由 Agent 请求正文自行声明。"""

from __future__ import annotations

from dataclasses import dataclass
from hmac import compare_digest

from itsdangerous import BadData, SignatureExpired, URLSafeTimedSerializer


class InvalidSessionError(PermissionError):
    """登录码或签名会话无效。"""


@dataclass(frozen=True)
class CustomerPrincipal:
    """服务端从签名令牌恢复的可信顾客身份。"""

    customer_id: str
    identity_verified: bool = True


@dataclass(frozen=True)
class ReviewerPrincipal:
    """服务端从签名令牌恢复的人工审核身份。"""

    reviewer_id: str


class DemoSessionService:
    """用于本地作品演示的短期签名会话；生产系统应替换为 SSO/OAuth。"""

    def __init__(
        self,
        *,
        secret: str,
        access_code: str,
        reviewer_access_code: str,
        max_age_seconds: int,
    ) -> None:
        """配置签名密钥、演示访问码和有效期。"""

        self.serializer = URLSafeTimedSerializer(secret_key=secret, salt="serviceguard-session")
        self.access_code = access_code
        self.reviewer_access_code = reviewer_access_code
        self.max_age_seconds = max_age_seconds

    def issue(self, *, customer_id: str, access_code: str) -> str:
        """访问码正确时签发只包含顾客身份和角色的短期令牌。"""

        if not compare_digest(access_code, self.access_code):
            raise InvalidSessionError("演示访问码错误")
        return self.serializer.dumps({"sub": customer_id, "role": "customer", "verified": True})

    def verify(self, token: str) -> CustomerPrincipal:
        """校验签名、有效期、角色和主体字段。"""

        payload = self._verify_payload(token, expected_role="customer")
        return CustomerPrincipal(customer_id=str(payload["sub"]))

    def issue_reviewer(self, *, reviewer_id: str, access_code: str) -> str:
        """审核访问码正确时签发独立的人工审核令牌。"""

        if not compare_digest(access_code, self.reviewer_access_code):
            raise InvalidSessionError("人工审核访问码错误")
        return self.serializer.dumps({"sub": reviewer_id, "role": "reviewer", "verified": True})

    def verify_reviewer(self, token: str) -> ReviewerPrincipal:
        """只接受 reviewer 角色，顾客令牌不能批准高风险动作。"""

        payload = self._verify_payload(token, expected_role="reviewer")
        return ReviewerPrincipal(reviewer_id=str(payload["sub"]))

    def _verify_payload(self, token: str, *, expected_role: str) -> dict[str, object]:
        """共享签名和有效期校验，并严格匹配所需角色。"""

        try:
            payload = self.serializer.loads(token, max_age=self.max_age_seconds)
        except SignatureExpired as exc:
            raise InvalidSessionError("会话已经过期，请重新验证身份") from exc
        except BadData as exc:
            raise InvalidSessionError("会话签名无效") from exc
        subject = payload.get("sub") if isinstance(payload, dict) else None
        if (
            not isinstance(subject, str)
            or not subject.strip()
            or payload.get("role") != expected_role
            or payload.get("verified") is not True
        ):
            raise InvalidSessionError("会话内容无效")
        return payload
