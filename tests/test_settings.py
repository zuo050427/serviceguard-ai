"""配置层测试：证明默认离线、开启模型必须有 Key，并验证密钥脱敏和边界检查。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from serviceguard.domain.enums import AgentMode
from serviceguard.settings import Settings, SettingsError


class SettingsTests(unittest.TestCase):
    def test_defaults_are_offline_and_rule_based(self) -> None:
        settings = Settings.from_env({})

        self.assertFalse(settings.llm_enabled)
        self.assertEqual(settings.agent_mode, AgentMode.RULES)
        self.assertEqual(settings.masked_api_key, "<not-configured>")

    def test_llm_requires_api_key(self) -> None:
        with self.assertRaises(SettingsError):
            Settings.from_env({"SERVICEGUARD_LLM_ENABLED": "true"})

    def test_secret_is_not_in_repr_and_mask_is_safe(self) -> None:
        secret = "sk-test-super-secret-value"
        settings = Settings.from_env(
            {
                "SERVICEGUARD_LLM_ENABLED": "true",
                "DEEPSEEK_API_KEY": secret,
            }
        )

        self.assertNotIn(secret, repr(settings))
        self.assertEqual(settings.masked_api_key, "sk-...alue")

    def test_invalid_agent_mode_is_rejected(self) -> None:
        with self.assertRaises(SettingsError):
            Settings.from_env({"SERVICEGUARD_AGENT_MODE": "five_agents_everywhere"})


if __name__ == "__main__":
    unittest.main()
