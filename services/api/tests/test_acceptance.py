import json
import os
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.acceptance import acceptance_client_request_id, main, run
from app.providers.base import AgentCompletion, ImageGenerationRequest
from app.providers.fake import TestAgentProvider, TestImageProvider


class RecordingPlanner(TestAgentProvider):
    def __init__(self):
        self.requests = []

    def complete(self, request):
        self.requests.append(request)
        return replace(super().complete(request), provider_request_id="offline-plan")


class RecordingQualityProvider:
    def __init__(self):
        self.requests = []

    def complete(self, request):
        self.requests.append(request)
        brief = request.messages[-1].content.split("结构化请求合同：", 1)[1].splitlines()[0]
        payload = {
            "passed": True, "score": 95, "summary": "本地验收通过", "defects": [],
            "requirement_checks": [
                {"requirement_id": item["id"], "status": "PASS", "evidence": "要求已完成"}
                for item in json.loads(brief)["required_changes"]
            ],
            "preservation_checks": [
                {"code": code, "status": "PASS", "evidence": "商品保持"}
                for code in ("PRODUCT_STRUCTURE", "TEXT_LOGO", "COLOR_MATERIAL", "UNREQUESTED_CHANGE")
            ],
        }
        return AgentCompletion(json.dumps(payload), provider_request_id="offline-review")


class AcceptanceTests(unittest.TestCase):
    def test_each_authorized_run_uses_a_session_scoped_request_id(self):
        first = acceptance_client_request_id("session-one")
        second = acceptance_client_request_id("session-two")

        self.assertEqual(first, "paid-acceptance-session-one")
        self.assertNotEqual(first, second)

    def test_cli_refuses_without_paid_flag_before_running_acceptance(self):
        with patch.object(sys, "argv", ["acceptance", "--project-root", "."]), patch("app.acceptance.run") as execute:
            with self.assertRaisesRegex(SystemExit, "--allow-paid-call"):
                main()
        execute.assert_not_called()

    def test_run_reopens_persisted_result_with_independent_fake_planner_and_reviewer(self):
        planner = RecordingPlanner()
        reviewer = RecordingQualityProvider()
        images = TestImageProvider()
        responses = []

        class RecordingClient(TestClient):
            def get(self, *args, **kwargs):
                response = super().get(*args, **kwargs)
                responses.append(response)
                return response

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data = root / "isolated-data"
            sample = root / "apps/web/public/samples/lingerie.png"
            sample.parent.mkdir(parents=True)
            sample.write_bytes(images.generate(ImageGenerationRequest(prompt="离线样图")).data)
            with patch.dict(os.environ, {
                "ARK_API_KEY": "fake-shared", "ARK_AGENT_API_KEY": "fake-planning", "ARK_IMAGE_API_KEY": "fake-image",
                "CREATION_ENGINE_TEST_MODE": "1", "CREATION_ENGINE_DATA_DIR": str(data),
                "CREATION_ENGINE_DATABASE_PATH": str(data / "acceptance.sqlite3"),
            }), patch("app.acceptance.ArkAgentProvider", side_effect=[planner, reviewer]), patch(
                "app.acceptance.ArkImageProvider", return_value=images,
            ), patch("app.acceptance.TestClient", RecordingClient):
                result = run(root)

            self.assertTrue(Path(result["result_path"]).is_file())
            persisted = json.loads(Path(result["report_path"]).read_text(encoding="utf-8"))
            self.assertEqual(persisted["generation_id"], result["generation_id"])

        self.assertEqual(result["agent_request_id"], "offline-plan")
        self.assertEqual(result["image_request_ids"], ["local-test-image"])
        self.assertEqual(result["quality_request_id"], "offline-review")
        self.assertEqual(result["quality_score"], 95)
        self.assertEqual(result["attempt_count"], 1)
        self.assertEqual(len(planner.requests), 1)
        self.assertTrue(planner.requests[0].tools)
        self.assertEqual(len(reviewer.requests), 1)
        self.assertEqual(reviewer.requests[0].tools, ())
        history, download = responses
        generation = next(item for item in history.json()["generations"] if item["id"] == result["generation_id"])
        self.assertIs(generation["deliverable"], True)
        self.assertEqual(download.request.url.params.get("download"), "1")
        self.assertTrue(download.headers.get("content-disposition", "").startswith("attachment"))


if __name__ == "__main__":
    unittest.main()
