import io
import json
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient
from PIL import Image

from app.config import Settings
from app.main import create_app
from app.providers.designkit import DesignKitProvider


_WORKSPACE = {"Origin": "http://localhost:3000"}


def sample(color="salmon"):
    buffer = io.BytesIO()
    Image.new("RGB", (30, 40), color).save(buffer, "PNG")
    return buffer.getvalue()


class DesignKitTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.settings = Settings(root, "", "agent", "image", root, root / "test.sqlite3")
        self.submit_count = 0
        self.poll_count = 0
        self.submit_timeout = False
        self.poll_responses = None
        self.transport = httpx.Client(transport=httpx.MockTransport(self.respond))
        self.addCleanup(self.transport.close)
        self.provider = DesignKitProvider("fake-token", http=self.transport)
        self.app = create_app(self.settings, designkit_provider=self.provider)
        self.client = TestClient(self.app, client=("127.0.0.1", 55000), headers=_WORKSPACE)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def respond(self, request):
        path = request.url.path
        if request.url.host == "openclaw-designkit-api.meitu.com":
            assert request.headers["X-Openclaw-AK"] == self.provider.token
            if path == "/maat/getsign":
                assert request.url.params["type"] == "openclaw"
                return httpx.Response(200, json={"code": 0, "data": {"upload_url": "https://images.meitudata.com/policy"}})
            if path.endswith("task_submit"):
                self.submit_count += 1
                body = json.loads(request.content)
                assert request.method == "POST" and request.url.params.get("transfer_id")
                assert body["platform"] == "taobao" and body["language"] == "Chinese" and body["aspect_ratio"] == "3:4"
                assert body["image_urls"] == ["https://images.meitudata.com/source.png"]
                assert body["product_info"] == "红金风格，标题好物精选"
                if self.submit_timeout:
                    raise httpx.ReadTimeout("simulated timeout", request=request)
                return httpx.Response(200, json={"code": 0, "data": {"batch_id": "kit-123"}})
            if path == "/v1/hackathon/query":
                assert request.url.params["batch_id"] == "kit-123"
                self.poll_count += 1
                if self.poll_responses is not None:
                    return httpx.Response(200, json={"code": 0, "data": self.poll_responses[self.poll_count - 1]})
                return httpx.Response(200, json={"code": 0, "data": {"items": {"kit-123": {"items": [
                    {"label": "主图", "res_img": "https://images.meitudata.com/hero.png"},
                    {"label": "场景图", "res_img": "https://images.meitudata.com/scene.png" if self.poll_count > 1 else ""},
                ]}}}})
        assert "x-openclaw-ak" not in request.headers
        if path == "/policy":
            return httpx.Response(200, json=[{"order": ["cloud"], "cloud": {
                "token": "upload-token", "key": "upload-key", "url": "https://upload.qiniup.com",
                "data": "https://images.meitudata.com/source.png",
            }}])
        if request.url.host == "upload.qiniup.com":
            assert request.method == "POST" and b"upload-token" in request.content and sample() in request.content
            return httpx.Response(200, json={"data": "https://images.meitudata.com/source.png"})
        if path in ("/hero.png", "/scene.png"):
            return httpx.Response(200, content=sample("salmon" if path == "/hero.png" else "blue"))
        raise AssertionError(path)

    def submit(self, request_id=None, headers=None):
        return self.client.post(
            "/api/v1/designkit/suites",
            data={"requestId": request_id or str(uuid4()), "description": "红金风格，标题好物精选", "aspectRatio": "3:4"},
            files={"file": ("product.png", sample(), "image/png")},
            headers=headers,
        )

    def test_progressive_download_adoption_and_same_task_after_app_restart(self):
        request_id = str(uuid4())
        response = self.submit(request_id)
        self.assertEqual(response.status_code, 202, response.text)
        job = response.json()
        self.assertEqual(self.submit(request_id).json()["id"], job["id"])
        self.assertEqual(self.submit_count, 1)
        uri = "/api/v1/designkit/suites/" + job["id"]
        first = self.client.post(uri + "/refresh").json()
        self.assertEqual((first["status"], first["total"], len(first["items"])), ("PROCESSING", 2, 1))
        item = first["items"][0]
        media = "/media/" + item["opaqueName"] + "?download=1"
        self.assertEqual(self.client.get(media).status_code, 409)
        draft = self.client.get(media + "&draft=1")
        self.assertEqual(draft.content, sample())
        self.assertIn("attachment", draft.headers["content-disposition"])
        adopted = self.client.put(uri + "/items/" + item["id"] + "/adoption", json={"adopted": True})
        self.assertTrue(adopted.json()["items"][0]["adopted"])
        self.assertEqual(self.client.get(media).content, sample())
        details = self.client.get(uri + "/items/" + item["id"]).json()
        self.assertEqual((details["width"], details["height"]), (30, 40))

        with TestClient(create_app(self.settings, designkit_provider=self.provider),
                        client=("127.0.0.1", 55000), headers=_WORKSPACE) as restarted:
            final = restarted.post(uri + "/refresh").json()
            self.assertEqual((final["status"], final["batchId"], len(final["items"])), ("COMPLETED", "kit-123", 2))
            self.assertTrue(final["items"][0]["adopted"])
            self.assertEqual(restarted.get("/api/v1/agent/sessions").json(), [])
        self.assertEqual(self.submit_count, 1)

    def test_disjoint_legacy_snapshots_accumulate_unique_slots_across_restart(self):
        self.poll_responses = [
            {"items": {"kit-123": {"items": [
                {"item_id": "hero", "label": "主图", "res_img": "https://images.meitudata.com/hero.png"},
            ]}}},
            {"items": {"kit-123": {"items": [
                {"item_id": "scene", "label": "场景图", "res_img": "https://images.meitudata.com/scene.png"},
                {"item_id": "missing", "label": "细节图", "status": "failed"},
            ]}}},
            {"status": "partial", "items": {}},
        ]
        job = self.submit().json()
        uri = "/api/v1/designkit/suites/" + job["id"] + "/refresh"
        first = self.client.post(uri).json()
        self.assertEqual(("PROCESSING", 1, ["主图"]),
                         (first["status"], first["total"], [item["label"] for item in first["items"]]))
        second = self.client.post(uri).json()
        self.assertEqual(("PROCESSING", 3, ["主图", "场景图"]),
                         (second["status"], second["total"], [item["label"] for item in second["items"]]))
        with TestClient(create_app(self.settings, designkit_provider=self.provider),
                        client=("127.0.0.1", 55000), headers=_WORKSPACE) as restarted:
            final = restarted.post(uri).json()
        self.assertEqual(("PARTIAL", 3, ["主图", "场景图"]),
                         (final["status"], final["total"], [item["label"] for item in final["items"]]))

    def test_explicit_expected_count_is_retained_when_the_next_response_omits_it(self):
        self.poll_responses = [
            {"items": {"kit-123": {"total": 2, "items": [
                {"item_id": "hero", "label": "主图", "res_img": "https://images.meitudata.com/hero.png"},
            ]}}},
            {"items": {"kit-123": {"items": [
                {"item_id": "scene", "label": "场景图", "res_img": "https://images.meitudata.com/scene.png"},
            ]}}},
        ]
        job = self.submit().json()
        uri = "/api/v1/designkit/suites/" + job["id"] + "/refresh"
        first = self.client.post(uri).json()
        self.assertEqual(("PROCESSING", 2, 1), (first["status"], first["total"], len(first["items"])))
        final = self.client.post(uri).json()
        self.assertEqual(("COMPLETED", 2, 2), (final["status"], final["total"], len(final["items"])))

    def test_stable_item_id_preserves_the_same_legacy_adopted_asset(self):
        self.poll_responses = [
            {"items": {"kit-123": {"items": [
                {"label": "主图", "res_img": "https://images.meitudata.com/hero.png"},
                {"label": "场景图"},
            ]}}},
            {"status": "completed", "total": 2, "items": {"kit-123": {"items": [
                {"item_id": "hero", "label": "主图", "res_img": "https://images.meitudata.com/hero.png"},
                {"item_id": "scene", "label": "场景图", "res_img": "https://images.meitudata.com/scene.png"},
            ]}}},
        ]
        job = self.submit().json()
        uri = "/api/v1/designkit/suites/" + job["id"]
        old = self.client.post(uri + "/refresh").json()["items"][0]
        self.client.put(uri + f"/items/{old['id']}/adoption", json={"adopted": True})
        with self.app.state.agent_repository.database.connect() as connection:
            connection.execute("UPDATE designkit_suites SET poll_state_json = '{}' WHERE id = ?", (job["id"],))

        final = self.client.post(uri + "/refresh").json()
        self.assertEqual(("COMPLETED", 2, 2), (final["status"], final["total"], len(final["items"])))
        self.assertEqual({**old, "adopted": True}, final["items"][0])

    def test_different_image_with_same_legacy_position_and_label_stays_distinct(self):
        self.poll_responses = [
            {"items": {"kit-123": {"items": [
                {"label": "商品图", "res_img": "https://images.meitudata.com/hero.png"},
            ]}}},
            {"status": "completed", "items": {"kit-123": {"items": [
                {"item_id": "scene", "label": "商品图", "res_img": "https://images.meitudata.com/scene.png"},
            ]}}},
        ]
        job = self.submit().json()
        uri = "/api/v1/designkit/suites/" + job["id"] + "/refresh"
        old = self.client.post(uri).json()["items"][0]
        final = self.client.post(uri).json()
        self.assertEqual(("COMPLETED", 2, 2), (final["status"], final["total"], len(final["items"])))
        self.assertEqual(old, final["items"][0])
        self.assertNotEqual(old["opaqueName"], final["items"][1]["opaqueName"])

    def test_explicit_failure_finishes_after_saving_its_available_result(self):
        self.poll_responses = [
            {"total": 2, "items": {"kit-123": {"items": [{"label": "主图"}, {"label": "场景图"}]}}},
            {"status": "failed", "items": {"kit-123": {"items": [
                {"label": "主图", "res_img": "https://images.meitudata.com/hero.png"},
            ]}}},
        ]
        job = self.submit().json()
        uri = "/api/v1/designkit/suites/" + job["id"] + "/refresh"
        self.assertEqual("PROCESSING", self.client.post(uri).json()["status"])
        final = self.client.post(uri).json()
        self.assertEqual(("PARTIAL", 2, ["主图"]), (final["status"], final["total"], [item["label"] for item in final["items"]]))

    def test_uncertain_submit_never_retries_paid_request(self):
        self.submit_timeout = True
        request_id = str(uuid4())
        job = self.submit(request_id).json()
        updated = self.client.post("/api/v1/designkit/suites/" + job["id"] + "/refresh").json()
        self.assertEqual(updated["status"], "UNKNOWN")
        self.assertEqual(self.submit(request_id).json()["id"], job["id"])
        self.assertEqual(self.submit_count, 1)
        self.assertEqual(self.poll_count, 0)

    def test_unconfigured_returns_actionable_status_without_creating_job(self):
        self.provider.token = ""
        self.assertEqual(self.client.get("/api/v1/designkit/capability").json(), {"configured": False, "tokenSource": None})
        self.assertEqual(self.submit().status_code, 503)
        self.assertEqual(self.client.get("/api/v1/designkit/suites").json(), [])

    def test_third_party_browser_cannot_trigger_a_paid_suite(self):
        self.assertEqual(self.submit(headers={"Origin": "https://unrelated.example"}).status_code, 403)
        self.assertEqual(self.submit_count, 0)
        self.assertEqual(self.client.get("/api/v1/designkit/suites").json(), [])

    def test_token_requires_a_loopback_client_and_explicit_workspace_origin(self):
        path = "/api/v1/designkit/token"
        token = {"token": "test-token-123"}
        bare_local = TestClient(self.app, client=("127.0.0.1", 55000))
        remote = TestClient(self.app, client=("192.0.2.42", 55000))
        for reply in (
            bare_local.post(path, json=token),
            bare_local.post(path, json=token, headers={"Origin": "null"}),
            bare_local.post(path, json=token, headers={"Origin": "http://localhost:3000.attacker.example"}),
            remote.post(path, json=token, headers=_WORKSPACE),
        ):
            self.assertEqual(403, reply.status_code)
        self.assertEqual("fake-token", self.provider.token)

    def test_no_origin_remote_client_cannot_mutate_suites(self):
        remote = TestClient(self.app, client=("192.0.2.42", 55000))
        uri = f"/api/v1/designkit/suites/{uuid4()}"
        self.assertEqual(403, remote.post(
            "/api/v1/designkit/suites",
            data={"requestId": str(uuid4()), "description": "红金风格，标题好物精选", "aspectRatio": "3:4"},
            files={"file": ("product.png", sample(), "image/png")},
        ).status_code)
        self.assertEqual(403, remote.post(uri + "/refresh").status_code)
        self.assertEqual(403, remote.put(uri + f"/items/{uuid4()}/adoption", json={"adopted": True}).status_code)
        self.assertEqual(self.submit_count, 0)

    def test_local_token_form_configures_the_service_without_echoing_the_token(self):
        self.assertEqual(self.client.get("/api/v1/designkit/capability").json(),
                         {"configured": True, "tokenSource": "environment"})
        token = "test-token-123"
        reply = self.client.post("/api/v1/designkit/token", json={"token": token},
                                 headers={"Origin": "http://localhost:3000"})
        self.assertEqual(reply.json(), {"configured": True, "tokenSource": "runtime"})
        self.assertNotIn(token, reply.text)
        self.assertEqual(self.client.get("/api/v1/designkit/capability").json(),
                         {"configured": True, "tokenSource": "runtime"})
        with TestClient(create_app(self.settings, designkit_provider=DesignKitProvider(http=self.transport))) as restarted:
            self.assertEqual(restarted.get("/api/v1/designkit/capability").json(),
                             {"configured": False, "tokenSource": None})
        self.assertEqual(self.submit_count, 0)

    def test_legacy_failed_generation_can_be_downloaded_and_adopted_without_overwriting_quality(self):
        repo = self.app.state.agent_repository
        store = self.app.state.media_store
        session = repo.create_session("历史测试")
        message = repo.create_message(session.id, "USER", "商品图")
        tool = repo.create_tool_call(session.id, message.id, "generate_product_image", {})
        source = store.save_upload(session.id, "source.png", "image/png", io.BytesIO(sample()))
        image = store.save_generated(session.id, sample(), "image/png")
        job = repo.create_generation(session.id, tool.id, source.id, prompt="商品图",
                                     model="image", aspect_ratio="3:4", size="30x40", output_format="png",
                                     status="FAILED")
        repo.update_generation(job.id, output_asset_id=image.id, quality_status="FAILED")
        self.assertEqual(self.client.get(f"/api/v1/generations/{job.id}").json()["rootSourceAssetId"], source.id)
        media = "/media/" + image.opaque_name + "?download=1"
        self.assertEqual(self.client.get(media).status_code, 409)
        self.assertEqual(self.client.get(media + "&draft=1").content, sample())
        response = self.client.put(f"/api/v1/generations/{job.id}/adoption", json={"adopted": True})
        self.assertEqual(response.json()["qualityStatus"], "FAILED")
        self.assertIsNotNone(response.json()["humanAdoptedAt"])
        self.assertEqual(self.client.get(media).content, sample())

    def test_only_completed_model_pass_or_audited_adoption_allows_official_generation_delivery(self):
        repo = self.app.state.agent_repository
        store = self.app.state.media_store
        session = repo.create_session("交付门测试")
        message = repo.create_message(session.id, "USER", "商品图")
        tool = repo.create_tool_call(session.id, message.id, "generate_product_image", {})
        source = store.save_upload(session.id, "source.png", "image/png", io.BytesIO(sample()))
        cases = (
            ("MODEL", "COMPLETED", "PASSED", True),
            ("MODEL", "FAILED", "PASSED", False),
            ("MODEL", "FAILED", "FAILED", False),
            ("MODEL", "FAILED", "ERROR", False),
            ("MODEL", "RUNNING", "PASSED", False),
            ("LEGACY", "COMPLETED", "PASSED", False),
            ("LOCAL", "COMPLETED", "PASSED", False),
        )
        for quality_source, status, quality_status, allowed in cases:
            with self.subTest(quality_source=quality_source, status=status, quality_status=quality_status):
                image = store.save_generated(session.id, sample(), "image/png")
                job = repo.create_generation(session.id, tool.id, source.id, prompt="商品图",
                                             model="image", aspect_ratio="3:4", size="30x40", output_format="png")
                repo.update_generation(job.id, status=status, quality_source=quality_source,
                                       quality_status=quality_status, output_asset_id=image.id, design={"id": job.id})
                uri = f"/api/v1/generations/{job.id}"
                payload = self.client.get(uri).json()
                self.assertEqual(payload["qualitySource"], quality_source)
                self.assertEqual(payload["deliverable"], allowed)
                self.assertEqual(payload["design"], {"id": job.id} if allowed else None)
                response = self.client.get(f"/media/{image.opaque_name}?download=1")
                self.assertEqual(response.status_code, 200 if allowed else 409)


    def test_local_paid_endpoints_require_explicit_workspace_origin(self):
        bare_local = TestClient(self.app, client=("127.0.0.1", 55000))
        job = self.submit().json()
        self.assertEqual(403, bare_local.post(
            "/api/v1/designkit/suites",
            data={"requestId": str(uuid4()), "description": "红金风格，标题好物精选"},
            files={"file": ("product.png", sample(), "image/png")},
        ).status_code)
        self.assertEqual(403, bare_local.post(
            f"/api/v1/designkit/suites/{job['id']}/refresh"
        ).status_code)
        self.assertEqual(403, bare_local.put(
            f"/api/v1/designkit/suites/{job['id']}/items/{uuid4()}/adoption",
            json={"adopted": True},
        ).status_code)
        self.assertEqual(1, self.submit_count)


if __name__ == "__main__":
    unittest.main()
