"""API 端到端测试：用 FastAPI TestClient 验证路由、事务、模式响应和人工审批。"""

import sys
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from serviceguard.api.app import create_app
from serviceguard.application.support_service import SupportService
from serviceguard.domain.enums import ActionType
from serviceguard.infrastructure.database import Database
from serviceguard.settings import Settings

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class ApiTests(unittest.TestCase):
    def setUp(self) -> None:
        database_url = "sqlite+pysqlite:///:memory:"
        self.database = Database(database_url)
        settings = Settings(database_url=database_url, llm_enabled=False)
        app = create_app(
            settings=settings,
            database=self.database,
            project_root=PROJECT_ROOT,
            seed_demo=True,
        )
        self.client_context = TestClient(app)
        self.client = self.client_context.__enter__()

    def tearDown(self) -> None:
        self.client_context.__exit__(None, None, None)
        self.database.dispose()

    def auth_headers(self, customer_id: str = "cust-001") -> dict[str, str]:
        """用演示访问码换取服务端签名身份。"""

        response = self.client.post(
            "/api/session",
            json={
                "customer_id": customer_id,
                "access_code": "serviceguard-demo",
            },
        )
        self.assertEqual(response.status_code, 200)
        return {"Authorization": f"Bearer {response.json()['access_token']}"}

    def reviewer_headers(self) -> dict[str, str]:
        """换取与顾客身份分离的人工审核令牌。"""

        response = self.client.post(
            "/api/reviewer-session",
            json={"access_code": "serviceguard-reviewer"},
        )
        self.assertEqual(response.status_code, 200)
        return {"Authorization": f"Bearer {response.json()['access_token']}"}

    def test_health_and_dashboard_use_seeded_demo_data(self) -> None:
        self.assertEqual(self.client.get("/api/health").json(), {"status": "ok"})

        response = self.client.get("/api/dashboard")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["customers"], 5)
        self.assertEqual(response.json()["tickets"], 3)
        self.assertFalse(response.json()["llm_enabled"])

    def test_workbench_and_static_assets_are_served(self) -> None:
        page = self.client.get("/")

        self.assertEqual(page.status_code, 200)
        self.assertIn("ServiceGuard AI", page.text)
        self.assertIn("人工审批队列", page.text)
        self.assertIn("智能混合 · 推荐", page.text)
        self.assertEqual(self.client.get("/static/styles.css").status_code, 200)
        self.assertEqual(self.client.get("/static/app.js").status_code, 200)

    def test_rules_agent_response_is_persisted_with_evidence(self) -> None:
        response = self.client.post(
            "/api/agent/respond",
            headers=self.auth_headers(),
            json={
                "mode": "rules",
                "message": "退款多久能到账？",
            },
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["mode"], "rules")
        self.assertEqual(payload["model_calls"], 0)
        self.assertTrue(payload["evidence"])

        detail = self.client.get(f"/api/runs/{payload['run_id']}")
        self.assertEqual(detail.status_code, 200)
        self.assertTrue(detail.json()["tool_calls"])
        self.assertTrue(detail.json()["evidence"])

    def test_cross_customer_order_query_is_blocked(self) -> None:
        response = self.client.post(
            "/api/agent/respond",
            headers=self.auth_headers("cust-002"),
            json={
                "mode": "rules",
                "message": "查询这个订单",
                "order_id": "order-001",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "blocked")
        self.assertEqual(response.json()["evidence"], [])

    def test_smart_hybrid_persists_its_single_agent_route(self) -> None:
        response = self.client.post(
            "/api/agent/respond",
            headers=self.auth_headers(),
            json={
                "mode": "smart_hybrid",
                "message": "退款多久到账？",
            },
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["mode"], "smart_hybrid")
        self.assertEqual(payload["selected_mode"], "single_agent")
        self.assertEqual(payload["estimated_model_calls_saved"], 1)
        self.assertEqual(payload["model_calls"], 2)
        self.assertEqual(payload["trace"][0]["actor"], "hybrid_router")

        detail = self.client.get(f"/api/runs/{payload['run_id']}").json()
        self.assertEqual(detail["mode"], "smart_hybrid")
        self.assertEqual(detail["tool_calls"][0]["tool_name"], "route_request")

    def test_smart_hybrid_uses_policy_agent_for_high_risk_refund(self) -> None:
        response = self.client.post(
            "/api/agent/respond",
            headers=self.auth_headers("cust-004"),
            json={
                "mode": "smart_hybrid",
                "message": "我确认申请退款",
                "customer_confirmed": True,
                "order_id": "order-004",
                "ticket_id": "ticket-003",
            },
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["selected_mode"], "adaptive_multi_agent")
        self.assertEqual(payload["status"], "waiting_approval")
        self.assertEqual(payload["model_calls"], 4)
        self.assertTrue(any(item["actor"] == "policy_agent" for item in payload["trace"]))

    def test_confirmed_refund_enters_visible_human_approval_queue(self) -> None:
        response = self.client.post(
            "/api/agent/respond",
            headers=self.auth_headers("cust-004"),
            json={
                "mode": "rules",
                "message": "我确认申请退款",
                "customer_confirmed": True,
                "order_id": "order-004",
                "ticket_id": "ticket-003",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "waiting_approval")
        approvals = self.client.get("/api/approvals?status=pending").json()
        self.assertEqual(len(approvals), 1)
        self.assertEqual(approvals[0]["ticket_id"], "ticket-003")

    def test_agent_requires_signed_identity_and_rejects_body_spoofing(self) -> None:
        missing = self.client.post(
            "/api/agent/respond",
            json={"mode": "rules", "message": "退款多久到账？"},
        )
        self.assertEqual(missing.status_code, 401)

        spoofed = self.client.post(
            "/api/agent/respond",
            headers=self.auth_headers(),
            json={
                "mode": "rules",
                "message": "查询订单",
                "customer_id": "cust-004",
                "identity_verified": True,
            },
        )
        self.assertEqual(spoofed.status_code, 422)

    def test_multi_turn_conversation_rewrites_follow_up_and_persists_messages(self) -> None:
        headers = self.auth_headers()
        first = self.client.post(
            "/api/agent/respond",
            headers=headers,
            json={"mode": "rules", "message": "设备离线应该怎么办？"},
        )
        self.assertEqual(first.status_code, 200)
        conversation_id = first.json()["conversation_id"]

        second = self.client.post(
            "/api/agent/respond",
            headers=headers,
            json={
                "mode": "rules",
                "message": "那保修呢？",
                "conversation_id": conversation_id,
            },
        )

        self.assertEqual(second.status_code, 200)
        self.assertTrue(second.json()["query_rewritten"])
        self.assertEqual(second.json()["conversation_id"], conversation_id)
        detail = self.client.get(
            f"/api/conversations/{conversation_id}",
            headers=headers,
        )
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(len(detail.json()["messages"]), 4)
        self.assertEqual(
            [item["sequence_no"] for item in detail.json()["messages"]],
            [1, 2, 3, 4],
        )

    def test_conversation_boundary_and_missing_information_guard(self) -> None:
        owner_headers = self.auth_headers()
        created = self.client.post(
            "/api/agent/respond",
            headers=owner_headers,
            json={"mode": "rules", "message": "退款多久到账？"},
        ).json()
        other = self.client.get(
            f"/api/conversations/{created['conversation_id']}",
            headers=self.auth_headers("cust-002"),
        )
        self.assertEqual(other.status_code, 403)

        vague = self.client.post(
            "/api/agent/respond",
            headers=owner_headers,
            json={"mode": "rules", "message": "帮我处理一下"},
        )
        self.assertEqual(vague.status_code, 200)
        self.assertEqual(vague.json()["status"], "needs_clarification")
        self.assertEqual(vague.json()["missing_fields"], ["intent"])
        self.assertEqual(vague.json()["tool_calls"], 0)

    def test_long_term_memory_is_small_explicit_and_user_controllable(self) -> None:
        headers = self.auth_headers()
        response = self.client.post(
            "/api/agent/respond",
            headers=headers,
            json={
                "mode": "rules",
                "message": "以后请用英文回答，退款多久到账？",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["memory_count"], 1)

        memories = self.client.get("/api/memories", headers=headers).json()
        self.assertEqual(len(memories), 1)
        self.assertEqual(memories[0]["key"], "response_language")
        self.assertEqual(memories[0]["value"], "en")

        business_fact = self.client.post(
            "/api/agent/respond",
            headers=headers,
            json={
                "mode": "rules",
                "message": "我的订单是 order-001",
                "conversation_id": response.json()["conversation_id"],
            },
        )
        self.assertEqual(business_fact.status_code, 200)
        self.assertEqual(len(self.client.get("/api/memories", headers=headers).json()), 1)

        deleted = self.client.delete(
            f"/api/memories/{memories[0]['id']}",
            headers=headers,
        )
        self.assertEqual(deleted.status_code, 204)
        self.assertEqual(self.client.get("/api/memories", headers=headers).json(), [])

    def test_human_approval_can_only_be_decided_once(self) -> None:
        with self.database.session() as session:
            approval = SupportService(session).request_approval(
                ticket_id="ticket-003",
                action_type=ActionType.REFUND,
                request_reason="测试退款审批",
            )
            approval_id = approval.id

        response = self.client.post(
            f"/api/approvals/{approval_id}/decision",
            headers=self.reviewer_headers(),
            json={
                "approved": True,
                "review_reason": "证据完整，同意进入后续人工执行",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "approved")

        duplicate = self.client.post(
            f"/api/approvals/{approval_id}/decision",
            headers=self.reviewer_headers(),
            json={
                "approved": False,
                "review_reason": "不应允许重复决定",
            },
        )
        self.assertEqual(duplicate.status_code, 400)

    def test_customer_or_anonymous_token_cannot_decide_human_approval(self) -> None:
        with self.database.session() as session:
            approval = SupportService(session).request_approval(
                ticket_id="ticket-003",
                action_type=ActionType.REFUND,
                request_reason="测试审核角色隔离",
            )
            approval_id = approval.id

        payload = {"approved": True, "review_reason": "不应通过"}
        anonymous = self.client.post(
            f"/api/approvals/{approval_id}/decision",
            json=payload,
        )
        customer = self.client.post(
            f"/api/approvals/{approval_id}/decision",
            headers=self.auth_headers("cust-004"),
            json=payload,
        )

        self.assertEqual(anonymous.status_code, 401)
        self.assertEqual(customer.status_code, 401)


if __name__ == "__main__":
    unittest.main()
