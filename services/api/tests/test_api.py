import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.providers.fake import TestAgentProvider
from app.quality import ImageQualityReviewer


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(create_app())

    def test_workbench_routes_are_deprecated_in_the_api_schema(self):
        paths = self.client.get("/openapi.json").json()["paths"]
        legacy_operations = (
            ("/api/v1/skills", "get"),
            ("/api/v1/dashboard", "get"),
            ("/api/v1/skill-runs", "post"),
            ("/api/v1/tasks/{task_id}/transitions", "post"),
            ("/api/v1/agent/runs", "post"),
            ("/api/v1/designs/{design_id}/versions", "post"),
            ("/api/v1/reviews", "post"),
        )
        for path, method in legacy_operations:
            with self.subTest(path=path, method=method):
                self.assertTrue(paths[path][method].get("deprecated", False))
        self.assertFalse(paths["/health"]["get"].get("deprecated", False))

    def test_skills_endpoint_returns_twelve_versioned_skills(self):
        response = self.client.get("/api/v1/skills")

        self.assertEqual(200, response.status_code)
        skills = response.json()
        self.assertEqual(12, len(skills))
        self.assertEqual("listing-images", skills[0]["id"])
        self.assertTrue(all(skill["version"] == "1.0.0" for skill in skills))

    def test_dashboard_contains_summary_tasks_and_reviews(self):
        response = self.client.get("/api/v1/dashboard")

        self.assertEqual(200, response.status_code)
        payload = response.json()
        self.assertEqual("早上好，林设计", payload["greeting"])
        self.assertEqual(6, len(payload["skills"]))
        self.assertGreaterEqual(len(payload["tasks"]), 1)
        self.assertEqual(4, payload["summary"]["pendingReview"])
        self.assertEqual(4, len(payload["reviews"]))

    def test_skill_run_creates_queued_task(self):
        response = self.client.post(
            "/api/v1/skill-runs",
            json={
                "skillId": "listing-images",
                "creatorId": "user-1",
                "title": "轻盈塑形内衣春季上新套图",
                "inputs": {"platform": "天猫", "ratio": "1:1"},
            },
        )

        self.assertEqual(201, response.status_code)
        task = response.json()
        self.assertEqual("QUEUED", task["status"])
        self.assertEqual("listing-images", task["skillId"])
        self.assertEqual(5, task["progress"])

    def test_task_transition_endpoint_advances_task(self):
        created = self.client.post(
            "/api/v1/skill-runs",
            json={
                "skillId": "listing-images",
                "creatorId": "user-1",
                "title": "商品套图",
                "inputs": {},
            },
        ).json()

        response = self.client.post(
            f"/api/v1/tasks/{created['id']}/transitions",
            json={"target": "RUNNING"},
        )

        self.assertEqual(200, response.status_code)
        self.assertEqual("RUNNING", response.json()["status"])

    def test_agent_routes_ecommerce_prompt_to_listing_skill(self):
        response = self.client.post(
            "/api/v1/agent/runs",
            json={"prompt": "为这款内衣生成一套电商商品主图", "creatorId": "user-1"},
        )

        self.assertEqual(200, response.status_code)
        plan = response.json()
        self.assertEqual("listing-images", plan["skillId"])
        self.assertEqual(["分析需求", "生成候选", "人工审核"], plan["steps"])

    def test_design_versions_increment_and_keep_layer_changes(self):
        first = self.client.post(
            "/api/v1/designs/design-1/versions",
            json={"layers": [{"id": "title", "content": "轻盈支撑"}]},
        )
        second = self.client.post(
            "/api/v1/designs/design-1/versions",
            json={"layers": [{"id": "title", "content": "轻盈支撑 自在呼吸"}]},
        )

        self.assertEqual(201, first.status_code)
        self.assertEqual(2, second.json()["version"])
        self.assertEqual("轻盈支撑 自在呼吸", second.json()["layers"][0]["content"])

    def test_reviewer_can_approve_task_waiting_for_review(self):
        created = self.client.post(
            "/api/v1/skill-runs",
            json={
                "skillId": "listing-images",
                "creatorId": "user-1",
                "title": "商品套图",
                "inputs": {},
            },
        ).json()
        self.client.post(
            f"/api/v1/tasks/{created['id']}/transitions",
            json={"target": "RUNNING"},
        )
        self.client.post(
            f"/api/v1/tasks/{created['id']}/transitions",
            json={"target": "NEEDS_REVIEW"},
        )

        response = self.client.post(
            "/api/v1/reviews",
            json={
                "taskId": created["id"],
                "actorId": "reviewer-1",
                "roles": ["REVIEWER"],
                "decision": "APPROVE",
            },
        )

        self.assertEqual(200, response.status_code)
        self.assertEqual("APPROVED", response.json()["status"])


    def test_promotion_preview_exposes_platform_flag(self):
        response = self.client.post(
            "/api/v1/generations/promotion-layout/preview",
            json={"text": "生成促销主图，加象牙白展台，主标题「好物精选」"},
        )
        self.assertEqual(200, response.status_code)
        self.assertTrue(response.json()["showPlatform"])

    def test_injecting_only_an_agent_provider_keeps_the_real_quality_reviewer(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = Settings(root, "", "agent", "image", root, root / "test.sqlite3")
            with TestClient(create_app(settings, agent_provider=TestAgentProvider())) as client:
                self.assertIsInstance(client.app.state.quality_reviewer, ImageQualityReviewer)


if __name__ == "__main__":
    unittest.main()
