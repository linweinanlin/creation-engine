import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.providers.base import AgentCompletion, GeneratedImage
from app.quality import (
    PRESERVATION_CODES,
    PreservationCheck,
    QualityReport,
    RequirementCheck,
)


class QuietAgent:
    def complete(self, request):
        return AgentCompletion("无需生成。")


class QuietImage:
    def generate(self, request):
        return GeneratedImage(b"not-used", "image/png")


class LearningApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        settings = Settings(
            project_root=root, api_key="test", agent_model="agent", image_model="image",
            data_dir=root / ".data", database_path=root / ".data" / "agent.sqlite3",
        )
        self.context = TestClient(create_app(settings, QuietAgent(), QuietImage()))
        self.client = self.context.__enter__()
        service = self.client.app.state.learning_service
        service.process_turn(type("Turn", (), {
            "user_message": type("Message", (), {"id": "source-1"})(),
            "learning_observations": ({"type": "memory", "source_type": "EXPLICIT", "key": "ratio", "value": "3:4"},),
        })())
        self.approve_proposal = service.propose_skill({"model": "new-model"}, "模型候选", ["source-1"])
        self.reject_proposal = service.propose_skill({"external_data": "catalog"}, "外部数据候选", ["source-1"])
        repository = self.client.app.state.agent_repository
        session = repository.create_session("质量记忆 API")
        message = repository.create_message(session.id, "ASSISTANT", "执行")
        asset = repository.create_asset(
            session.id, "UPLOAD", "image/png", "source.png", "quality-api-source.png", 10
        )
        tool = repository.create_tool_call(
            session.id, message.id, "generate_product_image", {"prompt": "商品图"}
        )
        generation = repository.create_generation(
            session.id, tool.id, asset.id, prompt="商品图", model="image",
            aspect_ratio="1:1", size="2048x2048", output_format="png",
            request_brief={
                "required_changes": [{
                    "id": "req-1", "category": "DETAIL_CLEANUP", "label": "清理瑕疵",
                    "instruction": "去除多余杂物", "acceptance_criteria": "画面无干扰杂物",
                }],
                "preserve_rules": ["保持商品"],
                "forbidden_changes": ["不得添加水印"],
                "aspect_ratio": "1:1",
            },
        )
        service.record_user_feedback(
            generation.id, "HAND_ANATOMY", "用户指出手指粘连", "source-quality"
        )
        service.record_quality_failure(generation.id, QualityReport(
            False,
            70,
            (),
            "清理要求未完成",
            (RequirementCheck("req-1", "FAIL", "仍有杂物"),),
            tuple(PreservationCheck(code, "PASS", "已保持") for code in PRESERVATION_CODES),
        ))

    def tearDown(self):
        self.context.__exit__(None, None, None)
        self.temp_dir.cleanup()

    def test_memory_read_update_delete_and_audit(self):
        memory = next(
            item for item in self.client.get("/api/v1/learning/memories").json()
            if item["key"] == "ratio"
        )
        response = self.client.patch(f"/api/v1/learning/memories/{memory['id']}", json={"value": "1:1", "enabled": False})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["value"], "1:1")
        self.assertFalse(response.json()["enabled"])
        self.assertEqual(self.client.delete(f"/api/v1/learning/memories/{memory['id']}").status_code, 204)
        events = self.client.get("/api/v1/learning/audit").json()
        self.assertTrue(any(item["eventType"] == "MEMORY_DELETED" for item in events))

    def test_quality_memory_exposes_count_guidance_evidence_and_controls(self):
        memory = next(
            item for item in self.client.get("/api/v1/learning/memories").json()
            if item["key"] == "HAND_ANATOMY"
        )
        self.assertTrue(memory["id"].startswith("quality:"))
        self.assertEqual(memory["value"]["defectCode"], "HAND_ANATOMY")
        self.assertEqual(memory["value"]["occurrenceCount"], 1)
        self.assertIn("五指", memory["value"]["guidance"])
        self.assertEqual(memory["value"]["lastEvidence"], "用户指出手指粘连")
        disabled = self.client.patch(
            f"/api/v1/learning/memories/{memory['id']}", json={"enabled": False}
        )
        self.assertEqual(disabled.status_code, 200)
        self.assertFalse(disabled.json()["enabled"])
        self.assertEqual(
            self.client.delete(f"/api/v1/learning/memories/{memory['id']}").status_code,
            204,
        )
        self.assertFalse(any(
            item["key"] == "HAND_ANATOMY"
            for item in self.client.get("/api/v1/learning/memories").json()
        ))

    def test_requirement_memory_exposes_generic_category_and_controls(self):
        memory = next(
            item for item in self.client.get("/api/v1/learning/memories").json()
            if item["key"] == "DETAIL_CLEANUP"
        )
        self.assertTrue(memory["id"].startswith("requirement:"))
        self.assertEqual(memory["value"]["category"], "DETAIL_CLEANUP")
        self.assertEqual(memory["value"]["occurrenceCount"], 1)
        self.assertNotIn("仍有杂物", memory["value"]["lastEvidence"])
        disabled = self.client.patch(
            f"/api/v1/learning/memories/{memory['id']}", json={"enabled": False}
        )
        self.assertEqual(disabled.status_code, 200)
        self.assertFalse(disabled.json()["enabled"])
        self.assertEqual(
            self.client.delete(f"/api/v1/learning/memories/{memory['id']}").status_code,
            204,
        )

    def test_proposals_approval_rejection_versions_and_rollback(self):
        proposals = self.client.get("/api/v1/learning/proposals")
        self.assertEqual(proposals.status_code, 200)
        self.assertTrue(proposals.json()[0]["evaluation"])
        approved = self.client.post(f"/api/v1/learning/proposals/{self.approve_proposal['id']}/approve")
        self.assertEqual(approved.status_code, 200)
        self.assertEqual(approved.json()["status"], "CANARY")
        rejected = self.client.post(f"/api/v1/learning/proposals/{self.reject_proposal['id']}/reject", json={"reason": "暂不接入"})
        self.assertEqual(rejected.status_code, 200)
        versions = self.client.get("/api/v1/learning/skills/product-image-agent/versions").json()
        self.assertTrue(any(item["status"] == "ACTIVE" for item in versions))
        rollback = self.client.post("/api/v1/learning/skills/product-image-agent/rollback", json={"targetVersion": "1.0.0"})
        self.assertEqual(rollback.status_code, 200)
        self.assertEqual(rollback.json()["version"], "1.0.0")

    def test_submitted_user_message_is_learned_when_agent_has_no_observations(self):
        session = self.client.post("/api/v1/agent/sessions", json={"title": "明确偏好"}).json()
        turn = self.client.post(f"/api/v1/agent/sessions/{session['id']}/messages", data={
            "content": "以后都用 3:4", "clientRequestId": "preference-1",
        })
        self.assertEqual(turn.status_code, 200)
        memories = {item["key"]: item for item in self.client.get("/api/v1/learning/memories").json()}
        self.assertIn("aspect_ratio", memories)
        memory = memories["aspect_ratio"]
        self.assertEqual(memory["value"], "3:4")
        self.assertEqual(memory["sourceType"], "EXPLICIT")
        self.assertEqual(memory["sourceMessageId"], turn.json()["userMessage"]["id"])

    def test_canary_endpoint_validates_metrics_version_and_skill_then_completes(self):
        candidate_id = self.approve_proposal["skill_version_id"]
        endpoint = "/api/v1/learning/skills/product-image-agent/canary/complete"
        metrics = {"success_rate": 1, "critical_failure_rate": 0, "cost_estimate": 1}
        payload = {"skillVersionId": candidate_id, "metrics": metrics}
        self.assertEqual(self.client.post(endpoint, json=payload).status_code, 409)
        self.client.post(f"/api/v1/learning/proposals/{self.approve_proposal['id']}/approve")
        wrong_skill = endpoint.replace("product-image-agent", "another-skill")
        self.assertEqual(self.client.post(wrong_skill, json=payload).status_code, 404)
        self.assertEqual(self.client.post(endpoint, json={**payload, "metrics": {"success_rate": 1}}).status_code, 422)
        result = self.client.post(endpoint, json=payload)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["status"], "ACTIVE")
        self.assertEqual(self.client.post(endpoint, json=payload).status_code, 409)

    def test_canary_endpoint_retires_candidate_on_regression(self):
        approved = self.client.post(f"/api/v1/learning/proposals/{self.approve_proposal['id']}/approve").json()
        result = self.client.post("/api/v1/learning/skills/product-image-agent/canary/complete", json={
            "skillVersionId": approved["id"],
            "metrics": {"success_rate": 0.6, "critical_failure_rate": 0, "cost_estimate": 1},
        })
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["status"], "RETIRED")
        versions = self.client.get("/api/v1/learning/skills/product-image-agent/versions").json()
        self.assertEqual([item["version"] for item in versions if item["status"] == "ACTIVE"], ["1.0.0"])

    def test_protected_policy_budget_allowlist_and_audit_have_no_mutation_endpoints(self):
        requests = (
            ("patch", "/api/v1/learning/approval-policy"),
            ("patch", "/api/v1/learning/budget-limit"),
            ("patch", "/api/v1/learning/tool-allowlist"),
            ("delete", "/api/v1/learning/audit/anything"),
        )
        for method, path in requests:
            with self.subTest(path=path):
                response = getattr(self.client, method)(path, json={}) if method == "patch" else getattr(self.client, method)(path)
                self.assertEqual(response.status_code, 404)


if __name__ == "__main__":
    unittest.main()
