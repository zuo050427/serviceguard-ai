"""集中读取项目配置，并避免 API Key 等敏感信息被意外打印。

默认关闭大模型，因此数据库、业务规则和检索模块都可以离线学习和测试，
不会因为运行普通测试而消耗 DeepSeek 额度。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from os import environ

from serviceguard.domain.enums import AgentMode


class SettingsError(ValueError):
    """配置缺失或格式错误时抛出的统一异常。"""


def _parse_bool(value: str) -> bool:
    """把环境变量中的字符串转换为布尔值，拒绝含糊的拼写。"""

    # 环境变量没有真正的 bool 类型，所以先去除空格并统一成小写。
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise SettingsError(f"invalid boolean value: {value!r}")


@dataclass(frozen=True)
class Settings:
    """项目运行参数。

    ``frozen=True`` 表示创建后不能再修改，避免程序运行到一半配置突然变化。
    ``repr=False`` 则保证打印 Settings 时不会泄露 API Key。
    """

    environment: str = "development"
    database_url: str = "sqlite:///./data/serviceguard.db"
    llm_enabled: bool = False
    agent_mode: AgentMode = AgentMode.RULES
    deepseek_api_key: str = field(default="", repr=False)
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-v4-pro"
    session_secret: str = field(default="serviceguard-local-secret", repr=False)
    demo_access_code: str = field(default="serviceguard-demo", repr=False)
    reviewer_access_code: str = field(default="serviceguard-reviewer", repr=False)
    session_max_age_seconds: int = 3_600
    max_tool_calls: int = 8
    max_agent_steps: int = 12
    max_cost_rmb: float = 0.20

    def __post_init__(self) -> None:
        """对象创建后立即校验互相依赖的配置和预算边界。"""

        # 只有显式开启 LLM 时才强制要求 Key，离线模式不受影响。
        if self.llm_enabled and not self.deepseek_api_key:
            raise SettingsError("DEEPSEEK_API_KEY is required when LLM is enabled")
        if self.max_tool_calls < 1:
            raise SettingsError("max_tool_calls must be positive")
        if self.max_agent_steps < 1:
            raise SettingsError("max_agent_steps must be positive")
        if self.max_cost_rmb <= 0:
            raise SettingsError("max_cost_rmb must be positive")
        if len(self.session_secret) < 16:
            raise SettingsError("session_secret must contain at least 16 characters")
        if not self.demo_access_code:
            raise SettingsError("demo_access_code cannot be empty")
        if not self.reviewer_access_code:
            raise SettingsError("reviewer_access_code cannot be empty")
        if self.session_max_age_seconds < 60:
            raise SettingsError("session_max_age_seconds must be at least 60")
        if self.environment == "production" and self.session_secret == "serviceguard-local-secret":
            raise SettingsError("production must configure SERVICEGUARD_SESSION_SECRET")
        if (
            self.environment == "production"
            and self.reviewer_access_code == "serviceguard-reviewer"
        ):
            raise SettingsError("production must configure SERVICEGUARD_REVIEWER_ACCESS_CODE")

    @classmethod
    def from_env(cls, source: Mapping[str, str] | None = None) -> Settings:
        """从环境变量构造配置；测试可以传入字典，避免污染真实环境。"""

        values = environ if source is None else source
        try:
            mode = AgentMode(values.get("SERVICEGUARD_AGENT_MODE", "rules"))
        except ValueError as exc:
            allowed = ", ".join(item.value for item in AgentMode)
            raise SettingsError(f"invalid agent mode; expected one of: {allowed}") from exc

        return cls(
            environment=values.get("SERVICEGUARD_ENV", "development"),
            database_url=values.get(
                "SERVICEGUARD_DATABASE_URL", "sqlite:///./data/serviceguard.db"
            ),
            llm_enabled=_parse_bool(values.get("SERVICEGUARD_LLM_ENABLED", "false")),
            agent_mode=mode,
            deepseek_api_key=values.get("DEEPSEEK_API_KEY", "").strip(),
            deepseek_base_url=values.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
            deepseek_model=values.get("DEEPSEEK_MODEL", "deepseek-v4-pro"),
            session_secret=values.get("SERVICEGUARD_SESSION_SECRET", "serviceguard-local-secret"),
            demo_access_code=values.get("SERVICEGUARD_DEMO_ACCESS_CODE", "serviceguard-demo"),
            reviewer_access_code=values.get(
                "SERVICEGUARD_REVIEWER_ACCESS_CODE", "serviceguard-reviewer"
            ),
            session_max_age_seconds=int(values.get("SERVICEGUARD_SESSION_MAX_AGE_SECONDS", "3600")),
            max_tool_calls=int(values.get("SERVICEGUARD_MAX_TOOL_CALLS", "8")),
            max_agent_steps=int(values.get("SERVICEGUARD_MAX_AGENT_STEPS", "12")),
            max_cost_rmb=float(values.get("SERVICEGUARD_MAX_COST_RMB", "0.20")),
        )

    @property
    def masked_api_key(self) -> str:
        """返回可用于诊断的脱敏 Key，绝不返回完整密钥。"""

        if not self.deepseek_api_key:
            return "<not-configured>"
        if len(self.deepseek_api_key) <= 8:
            return "********"
        return f"{self.deepseek_api_key[:3]}...{self.deepseek_api_key[-4:]}"
