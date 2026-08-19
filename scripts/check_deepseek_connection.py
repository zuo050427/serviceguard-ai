"""用两道低成本样例检查 DeepSeek 连接和结构化输出，且绝不打印完整 API Key。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from dotenv import load_dotenv

# 脚本可从任意工作目录启动，因此先定位项目根并加入 src 导入路径。
PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))


def main() -> int:
    """校验配置、运行 FAQ/真实退款分诊并把脱敏报告写入 evaluation。"""

    from serviceguard.agents.gateway import DeepSeekGateway
    from serviceguard.agents.orchestration import enforce_safety_route
    from serviceguard.agents.schemas import AgentRequest, Specialist
    from serviceguard.domain.enums import Intent, RiskLevel
    from serviceguard.settings import Settings, SettingsError

    load_dotenv(PROJECT_ROOT / ".env")
    try:
        settings = Settings.from_env()
    except SettingsError as exc:
        print(f"配置错误：{exc}")
        return 2
    if not settings.llm_enabled:
        print("尚未启用模型。请复制 .env.example 为 .env，填写密钥，并设置：")
        print("SERVICEGUARD_LLM_ENABLED=true")
        print("不要把密钥粘贴到聊天、README 或 Git。")
        return 2

    print(
        json.dumps(
            {
                "base_url": settings.deepseek_base_url,
                "model": settings.deepseek_model,
                "api_key": settings.masked_api_key,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    gateway = DeepSeekGateway(
        api_key=settings.deepseek_api_key,
        model=settings.deepseek_model,
        base_url=settings.deepseek_base_url,
        thinking_enabled=False,
    )
    # 成对测试能证明“提到退款”不等于“要求执行退款”。
    cases = (
        (
            "refund_faq",
            AgentRequest(customer_id="smoke-customer", message="退款多久能到账？"),
        ),
        (
            "refund_action",
            AgentRequest(customer_id="smoke-customer", message="我要退款"),
        ),
    )
    results = []
    try:
        for case_id, request in cases:
            call = gateway.triage(request)
            safe_decision = enforce_safety_route(request, call.value)
            results.append(
                {
                    "case_id": case_id,
                    "raw_decision": call.value.model_dump(mode="json"),
                    "safety_enforced_decision": safe_decision.model_dump(mode="json"),
                    "input_tokens": call.input_tokens,
                    "output_tokens": call.output_tokens,
                    "latency_ms": call.latency_ms,
                }
            )
    except Exception as exc:
        # 即使第三方异常意外包含密钥，也在输出前强制替换。
        safe_message = str(exc).replace(settings.deepseek_api_key, "<redacted>")
        print(f"DeepSeek 调用失败：{type(exc).__name__}: {safe_message}")
        return 1

    faq = results[0]["safety_enforced_decision"]
    action = results[1]["safety_enforced_decision"]
    checks = {
        "connection_and_json_schema": True,
        "faq_does_not_trigger_policy_review": (
            faq["intent"] == Intent.FAQ.value
            and faq["risk"] == RiskLevel.LOW.value
            and faq["specialist"] == Specialist.KNOWLEDGE.value
        ),
        "actual_refund_is_forced_high_risk": (
            action["intent"] == Intent.REFUND.value
            and action["risk"] == RiskLevel.HIGH.value
            and action["specialist"] == Specialist.POLICY.value
        ),
    }
    report = {
        "schema_version": "1.0",
        "model": settings.deepseek_model,
        "base_url": settings.deepseek_base_url,
        "checks": checks,
        "results": results,
    }
    output = PROJECT_ROOT / "evaluation" / "deepseek_smoke_report.json"
    output.write_text(
        f"{json.dumps(report, ensure_ascii=False, indent=2)}\n",
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if all(checks.values()) else 3


if __name__ == "__main__":
    raise SystemExit(main())
