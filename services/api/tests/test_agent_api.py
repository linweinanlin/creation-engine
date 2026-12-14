import io
import re
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

from fastapi.testclient import TestClient
from PIL import Image

from app.config import Settings
from app.main import create_app
from app.providers.base import AgentCompletion, AgentToolCall, GeneratedImage


def png_bytes(color=(90, 180, 120)):
    stream = io.BytesIO()
    Image.new("RGB", (12, 12), color).save(stream, "PNG")
    return stream.getvalue()


class ApiAgentProvider:
    def __init__(self):
        self.requests = []

    def complete(self, request):
        self.requests.append(request)
        if request.messages[-1].role == "tool":
            return AgentCompletion("已开始生成。")
        user = next(message for message in reversed(request.messages) if message.role == "user")
        target = re.search(r"选择(修改|重试)目标 generation_id=([0-9a-f-]+)", user.content)
        if target:
            action, generation_id = target.groups()
            name, arguments = (
                ("edit_previous_image", {"source_generation_id": generation_id, "instruction": "背景改为冷色"})
                if action == "修改" else ("retry_generation", {"generation_id": generation_id})
            )
            return AgentCompletion("", (AgentToolCall("api-targeted-call", name, arguments),))
        match = re.search(r"附件资源ID：([0-9a-f-]+)", user.content)
        if not match:
            return AgentCompletion("请先上传商品图。")
        return AgentCompletion(
            "",
            (
                AgentToolCall(
                    "api-call",
                    "generate_product_image",
                    {
                        "input_asset_id": match.group(1),
                        "prompt": "暖色浴室商品图",
                        "aspect_ratio": "3:4",
                    },
                ),
            ),
        )


class ApiImageProvider:
    def __init__(self):
        self.requests = []

    def generate(self, request):
        self.requests.append(request)
        return GeneratedImage(png_bytes(), "image/png", "api-image-request")


class AgentApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.settings = Settings(
            project_root=self.root,
            api_key="server-only-secret",
            agent_model="agent-test",
            image_model="image-test",
            data_dir=self.root / ".data",
            database_path=self.root / ".data" / "agent.sqlite3",
        )
        self.agent = ApiAgentProvider()
        self.image = ApiImageProvider()
        self.client_context = TestClient(
            create_app(
                settings=self.settings,
                agent_provider=self.agent,
                image_provider=self.image,
            )
        )
        self.client = self.client_context.__enter__()

    def tearDown(self):
        self.client_context.__exit__(None, None, None)
        self.temp_dir.cleanup()

    def create_session(self):
        response = self.client.post("/api/v1/agent/sessions", json={"title": "API 会话"})
        self.assertEqual(response.status_code, 201)
        return response.json()

    def wait_generation(self, generation_id):
        deadline = time.time() + 2
        while time.time() < deadline:
            response = self.client.get(f"/api/v1/generations/{generation_id}")
            self.assertEqual(response.status_code, 200)
            if response.json()["status"] in ("COMPLETED", "FAILED"):
                return response.json()
            time.sleep(0.02)
        self.fail("generation did not finish")

    def test_capability_reports_models_and_limits_without_secret(self):
        response = self.client.get("/api/v1/capabilities/agent")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["configured"])
        self.assertEqual(payload["agentModel"], "agent-test")
        self.assertEqual(payload["imageModel"], "image-test")
        self.assertEqual(payload["maxUploadBytes"], 30 * 1024 * 1024)
        self.assertNotIn("key", str(payload).lower())
        self.assertNotIn("server-only-secret", response.text)

    def test_main_image_uses_distinct_product_and_style_attachments(self):
        session = self.create_session()
        product = png_bytes()
        style = png_bytes((205, 5, 30))
        response = self.client.post(
            f"/api/v1/agent/sessions/{session['id']}/messages",
            data={"content": "做 1:1 电商主图，用参考图红金边框，价格 89 元", "clientRequestId": "style-reference"},
            files={"file": ("product.png", product, "image/png"),
                   "styleReference": ("layout.png", style, "image/png")},
        )
        self.assertEqual(response.status_code, 200, response.text)
        final = self.wait_generation(response.json()["generation"]["id"])
        self.assertEqual(final["qualityStatus"], "PASSED")
        self.assertEqual(final["aspectRatio"], "1:1")
        self.assertEqual([image.data for image in self.agent.requests[0].messages[-1].images], [product, style])
        request = self.image.requests[0]
        self.assertEqual([image.data for image in request.source_images], [product, style])
        self.assertIn("价格 89 元", request.prompt)
        self.assertIn("只借鉴", request.prompt)
        brief = final["requestBrief"]
        self.assertNotEqual(brief["styleReferenceAssetId"], final["rootSourceAssetId"])
        self.assertIn("style-reference", [item["requirementId"] for item in final["qualityReview"]["requirementChecks"]])

    def test_named_style_reference_cannot_be_silently_omitted(self):
        session = self.create_session()
        response = self.client.post(
            f"/api/v1/agent/sessions/{session['id']}/messages",
            data={"content": "生成电商促销主图，借鉴风格参考图的红金促销布局。", "clientRequestId": "missing-style"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("风格参考图", response.json()["detail"])
        self.assertEqual(self.agent.requests, [])
        self.assertEqual(self.image.requests, [])

    def test_selected_generation_is_passed_to_the_agent_without_inserting_id_into_conversation(self):
        session = self.create_session()
        path = f"/api/v1/agent/sessions/{session['id']}/messages"
        first = self.client.post(path, data={"content": "给商品生成场景图", "clientRequestId": "original"},
                                 files={"file": ("product.png", png_bytes(), "image/png")})
        source = self.wait_generation(first.json()["generation"]["id"])
        user_text = "继续修改这张图：背景改为冷色"
        selection = {"content": user_text, "generationAction": "edit", "targetGenerationId": source["id"]}
        request_count = len(self.agent.requests)

        foreign_session = self.create_session()
        denied = self.client.post(f"/api/v1/agent/sessions/{foreign_session['id']}/messages",
                                  data={**selection, "clientRequestId": "foreign-edit"})
        self.assertEqual(denied.status_code, 400)
        self.assertEqual(len(self.agent.requests), request_count)

        response = self.client.post(path, data={**selection, "clientRequestId": "selected-edit"})
        self.assertEqual(response.status_code, 200, response.text)
        turn = response.json()
        self.assertEqual(turn["userMessage"]["content"], user_text)
        self.assertEqual(turn["generation"]["parentGenerationId"], source["id"])
        self.assertIn(source["id"], self.agent.requests[request_count].messages[-1].content)

        other_source = self.wait_generation(turn["generation"]["id"])
        repository = self.client.app.state.agent_repository
        repository.update_generation(other_source["id"], status="FAILED", quality_status="ERROR")
        retry_text = "请重试这次失败的任务"
        retry = self.client.post(path, data={"content": retry_text, "clientRequestId": "selected-retry",
                                            "generationAction": "retry", "targetGenerationId": other_source["id"]})
        self.assertEqual(retry.status_code, 200, retry.text)
        self.assertEqual(retry.json()["userMessage"]["content"], retry_text)
        self.assertEqual(retry.json()["toolCalls"][0]["arguments"]["generation_id"], other_source["id"])
        self.assertIsNotNone(retry.json()["generation"])

    def test_local_white_background_preserves_subject_and_requires_audited_adoption(self):
        session = self.create_session()
        source = Image.new("RGBA", (100, 100))
        source.paste((156, 88, 171, 255), (10, 20, 90, 80))
        source.paste((240, 180, 30, 255), (45, 45, 55, 55))
        image_bytes = io.BytesIO()
        source.save(image_bytes, "PNG")
        response = self.client.post(
            f"/api/v1/agent/sessions/{session['id']}/messages",
            data={"content": "本地做白底", "clientRequestId": "local-white", "mode": "local_white_background"},
            files={"file": ("cutout.png", image_bytes.getvalue(), "image/png")},
        )
        self.assertEqual(response.status_code, 200, response.text)
        turn = response.json()
        self.assertIsNotNone(turn["generation"])
        final = self.wait_generation(turn["generation"]["id"])
        self.assertEqual((final["status"], final["qualityStatus"], final["attemptCount"]),
                         ("COMPLETED", "UNREVIEWED", 1))
        self.assertEqual(final["qualitySource"], "LOCAL")
        self.assertIsNone(final["qualityScore"])
        self.assertIsNone(final["qualityReview"])
        self.assertFalse(final["deliverable"])
        delivered = self.client.get(f"/media/{final['outputAsset']['opaqueName']}")
        self.assertEqual(delivered.status_code, 200)
        media = f"/media/{final['outputAsset']['opaqueName']}?download=1"
        self.assertEqual(self.client.get(media).status_code, 409)
        adoption_url = f"/api/v1/generations/{final['id']}/adoption"
        adopted = self.client.put(adoption_url, json={"adopted": True})
        self.assertTrue(adopted.json()["deliverable"])
        event = self.client.app.state.agent_repository.list_audit_events()[0]
        self.assertEqual((event["event_type"], event["target_id"], event["payload"]["assetId"]),
                         ("GENERATION_ADOPTED", final["id"], final["outputAsset"]["id"]))
        download = self.client.get(media)
        self.assertTrue(download.headers.get("content-disposition", "").startswith("attachment"))
        self.assertEqual(download.content, delivered.content)
        self.assertFalse(self.client.put(adoption_url, json={"adopted": False}).json()["deliverable"])
        self.assertEqual(self.client.get(media).status_code, 409)
        self.assertEqual(self.client.app.state.agent_repository.list_audit_events()[0]["event_type"],
                         "GENERATION_ADOPTION_REVOKED")
        with Image.open(io.BytesIO(delivered.content)) as output:
            self.assertEqual(output.size, (2048, 2048))
            self.assertEqual(output.getpixel((0, 0)), (255, 255, 255))
            self.assertEqual(output.getpixel((1024, 1024)), (240, 180, 30))
            self.assertEqual(output.getpixel((1024, 1000)), (156, 88, 171))
        self.assertEqual(self.agent.requests, [])
        self.assertEqual(self.image.requests, [])

    def test_local_white_background_explains_opaque_png_without_calling_ark(self):
        session = self.create_session()
        response = self.client.post(
            f"/api/v1/agent/sessions/{session['id']}/messages",
            data={"content": "本地做白底", "clientRequestId": "opaque-white", "mode": "local_white_background"},
            files={"file": ("opaque.png", png_bytes(), "image/png")},
        )
        self.assertEqual(response.status_code, 200, response.text)
        final = self.wait_generation(response.json()["generation"]["id"])
        self.assertEqual(final["errorCode"], "TRANSPARENT_PRODUCT_REQUIRED")
        self.assertIn("透明底", final["errorMessage"])
        self.assertIsNone(final["outputAsset"])
        self.assertEqual(self.agent.requests, [])
        self.assertEqual(self.image.requests, [])


    def test_capability_and_messages_accept_independent_provider_keys(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            settings = Settings(
                project_root=root,
                api_key="",
                agent_api_key="agent-secret",
                image_api_key="image-secret",
                agent_model="agent-test",
                image_model="image-test",
                data_dir=root / ".data",
                database_path=root / ".data" / "agent.sqlite3",
            )
            agent = ApiAgentProvider()
            with TestClient(
                create_app(
                    settings=settings,
                    agent_provider=agent,
                    image_provider=ApiImageProvider(),
                )
            ) as client:
                capability = client.get("/api/v1/capabilities/agent").json()
                self.assertTrue(capability["configured"])
                self.assertTrue(capability["agentConfigured"])
                self.assertTrue(capability["imageConfigured"])

                session = client.post("/api/v1/agent/sessions", json={}).json()
                response = client.post(
                    f"/api/v1/agent/sessions/{session['id']}/messages",
                    data={"content": "先规划", "clientRequestId": "split-keys"},
                )
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(len(agent.requests), 1)

    def test_session_message_generation_history_media_and_idempotency(self):
        session = self.create_session()
        response = self.client.post(
            f"/api/v1/agent/sessions/{session['id']}/messages",
            data={"content": "做一张暖色浴室场景图", "clientRequestId": "api-request-1"},
            files={"file": ("product.png", png_bytes(), "image/png")},
        )
        self.assertEqual(response.status_code, 200, response.text)
        turn = response.json()
        self.assertEqual(turn["userMessage"]["content"], "做一张暖色浴室场景图")
        self.assertEqual(turn["assistantMessage"]["content"], "已开始生成。")
        self.assertEqual(turn["generation"]["status"], "QUEUED")
        completed = self.wait_generation(turn["generation"]["id"])
        self.assertEqual(completed["status"], "COMPLETED")
        self.assertEqual(completed["qualityStatus"], "PASSED")
        self.assertEqual(completed["qualityScore"], 95)
        self.assertEqual(completed["attemptCount"], 1)
        self.assertEqual(completed["qualityReview"]["verdict"], "PASSED")
        self.assertEqual(completed["rootSourceAssetId"], completed["sourceAssetId"])
        self.assertEqual(
            completed["requestBrief"]["requiredChanges"][0]["id"], "req-1"
        )
        self.assertEqual(len(completed["qualityReviews"]), 1)
        self.assertEqual(
            completed["qualityReviews"][0]["requirementChecks"][0]["status"], "PASS"
        )
        self.assertEqual(
            {item["code"] for item in completed["qualityReview"]["preservationChecks"]},
            {"PRODUCT_STRUCTURE", "TEXT_LOGO", "COLOR_MATERIAL", "UNREQUESTED_CHANGE"},
        )
        self.assertEqual(len(completed["attempts"]), 1)
        self.assertEqual(completed["attempts"][0]["providerRequestId"], "api-image-request")

        duplicate = self.client.post(
            f"/api/v1/agent/sessions/{session['id']}/messages",
            data={"content": "重复", "clientRequestId": "api-request-1"},
        )
        self.assertEqual(duplicate.status_code, 200)
        self.assertEqual(duplicate.json()["generation"]["id"], turn["generation"]["id"])
        self.assertEqual(len(self.agent.requests), 2)
        self.assertEqual(len(self.image.requests), 1)

        detail = self.client.get(f"/api/v1/agent/sessions/{session['id']}")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["session"]["id"], session["id"])
        self.assertEqual(len(detail.json()["messages"]), 2)
        self.assertEqual(detail.json()["generations"][0], completed)
        history = self.client.get("/api/v1/generations", params={"sessionId": session["id"]})
        self.assertEqual([item["id"] for item in history.json()], [turn["generation"]["id"]])

        media = self.client.get(f"/media/{completed['outputAsset']['opaqueName']}")
        self.assertEqual(media.status_code, 200)
        self.assertEqual(media.headers["content-type"], "image/png")
        self.assertEqual(media.content, png_bytes())

        sessions = self.client.get("/api/v1/agent/sessions")
        self.assertEqual(sessions.status_code, 200)
        self.assertEqual(sessions.json()[0]["id"], session["id"])

    def test_generation_payload_returns_two_ordered_itemized_reviews(self):
        repository = self.client.app.state.agent_repository
        session = repository.create_session("两轮质检")
        message = repository.create_message(session.id, "ASSISTANT", "执行")
        asset = repository.create_asset(
            session.id, "UPLOAD", "image/png", "source.png", "ordered-source.png", 10
        )
        tool = repository.create_tool_call(
            session.id, message.id, "generate_product_image", {"prompt": "商品图"}
        )
        brief = {
            "required_changes": [{
                "id": "req-1", "category": "DETAIL_CLEANUP", "label": "清理瑕疵",
                "instruction": "去除杂物", "acceptance_criteria": "无杂物",
            }],
            "preserve_rules": ["保持商品"],
            "forbidden_changes": ["不得添加水印"],
            "aspect_ratio": "1:1",
        }
        generation = repository.create_generation(
            session.id, tool.id, asset.id, prompt="商品图", model="image-test",
            aspect_ratio="1:1", size="2048x2048", output_format="png", status="FAILED",
            root_source_asset_id=asset.id, request_brief=brief,
        )
        preservation = [
            {"code": code, "status": "PASS", "evidence": "已保持"}
            for code in ("PRODUCT_STRUCTURE", "TEXT_LOGO", "COLOR_MATERIAL", "UNREQUESTED_CHANGE")
        ]
        reviews = []
        for attempt_number, summary in ((1, "第一轮未完成"), (2, "第二轮仍未完成")):
            attempt = repository.create_generation_attempt(
                generation.id, attempt_number, asset.id, f"提示 {attempt_number}",
                status="COMPLETED",
            )
            reviews.append(repository.create_quality_review(
                generation.id,
                attempt["id"],
                verdict="FAILED",
                score=70 - attempt_number,
                defects=[],
                requirement_checks=[{
                    "requirement_id": "req-1", "status": "FAIL", "evidence": "仍有杂物"
                }],
                preservation_checks=preservation,
                summary=summary,
            ))

        polled = self.client.get(f"/api/v1/generations/{generation.id}").json()
        history = self.client.get(f"/api/v1/agent/sessions/{session.id}").json()["generations"][0]

        self.assertEqual(polled, history)
        self.assertEqual(
            [item["summary"] for item in polled["qualityReviews"]],
            ["第一轮未完成", "第二轮仍未完成"],
        )
        self.assertEqual(polled["qualityReview"]["id"], reviews[1]["id"])
        self.assertEqual(polled["qualityReviews"][0]["attemptNumber"], 1)
        self.assertEqual(polled["qualityReviews"][1]["attemptNumber"], 2)
        self.assertEqual(
            polled["requestBrief"]["requiredChanges"][0]["acceptanceCriteria"], "无杂物"
        )

    def test_invalid_upload_fails_before_agent_provider(self):
        session = self.create_session()
        response = self.client.post(
            f"/api/v1/agent/sessions/{session['id']}/messages",
            data={"content": "生成", "clientRequestId": "bad-upload"},
            files={"file": ("fake.png", b"not-an-image", "image/png")},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.agent.requests, [])
        self.assertEqual(self.image.requests, [])

    def test_concurrent_duplicate_turn_with_two_files_only_registers_one_attachment_pair(self):
        session = self.create_session()
        url = f"/api/v1/agent/sessions/{session['id']}/messages"
        start = Barrier(2)

        def post_turn():
            start.wait(timeout=5)
            return self.client.post(
                url, data={"content": "做暖色浴室商品图", "clientRequestId": "same-multipart"},
                files={"file": ("product.png", png_bytes(), "image/png"),
                       "styleReference": ("style.png", png_bytes((40, 70, 120)), "image/png")},
            )

        with ThreadPoolExecutor(max_workers=2) as sender:
            requests = [sender.submit(post_turn) for _ in range(2)]
            responses = [item.result(timeout=10) for item in requests]
        for response in responses:
            self.assertEqual(response.status_code, 200, response.text)
        first, second = (response.json() for response in responses)
        self.assertEqual(second["userMessage"]["id"], first["userMessage"]["id"])
        self.assertEqual(second["assistantMessage"]["id"], first["assistantMessage"]["id"])
        self.assertEqual(second["generation"]["id"], first["generation"]["id"])
        self.wait_generation(first["generation"]["id"])
        self.assertEqual(len(self.agent.requests), 2)
        self.assertEqual(len(self.image.requests), 1)
        with self.client.app.state.agent_repository.database.connect() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM assets WHERE kind = 'UPLOAD'").fetchone()[0], 2)
        self.assertEqual(len(list((self.settings.data_dir / "media").iterdir())), 3)

    def test_invalid_reference_preserves_neither_attachment_and_allows_corrected_retry(self):
        session = self.create_session()
        url = f"/api/v1/agent/sessions/{session['id']}/messages"
        body = {"content": "做暖色浴室商品图", "clientRequestId": "bad-reference"}
        files = {"file": ("product.png", png_bytes(), "image/png"),
                 "styleReference": ("broken.png", b"not-an-image", "image/png")}
        response = self.client.post(url, data=body, files=files)
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(self.agent.requests, [])
        self.assertEqual(list((self.settings.data_dir / "media").iterdir()), [])
        with self.client.app.state.agent_repository.database.connect() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM assets").fetchone()[0], 0)

        files["styleReference"] = ("style.png", png_bytes((40, 70, 120)), "image/png")
        corrected = self.client.post(url, data=body, files=files)
        self.assertEqual(corrected.status_code, 200, corrected.text)
        self.assertIsNotNone(corrected.json()["generation"])

    def test_cors_allows_only_local_frontend_origins(self):
        allowed = self.client.options(
            "/api/v1/capabilities/agent",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "GET",
            },
        )
        self.assertEqual(allowed.status_code, 200)
        self.assertEqual(allowed.headers["access-control-allow-origin"], "http://localhost:3000")
        denied = self.client.options(
            "/api/v1/capabilities/agent",
            headers={
                "Origin": "https://evil.example",
                "Access-Control-Request-Method": "GET",
            },
        )
        self.assertEqual(denied.status_code, 400)
        self.assertNotIn("access-control-allow-origin", denied.headers)

    def test_unconfigured_ark_returns_503_without_fake_fallback(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            settings = Settings(
                project_root=root,
                api_key="",
                agent_model="agent-test",
                image_model="image-test",
                data_dir=root / ".data",
                database_path=root / ".data" / "agent.sqlite3",
            )
            with TestClient(create_app(settings=settings)) as client:
                session = client.post("/api/v1/agent/sessions", json={}).json()
                capability = client.get("/api/v1/capabilities/agent").json()
                self.assertFalse(capability["configured"])
                response = client.post(
                    f"/api/v1/agent/sessions/{session['id']}/messages",
                    data={"content": "生成", "clientRequestId": "no-key"},
                )
                self.assertEqual(response.status_code, 503)


if __name__ == "__main__":
    unittest.main()
