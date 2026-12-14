import base64
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from app.config import Settings
from app.providers.ark import ArkAgentProvider, ArkImageProvider
from app.providers.base import (
    AgentCompletionRequest,
    AgentMessage,
    ImageGenerationRequest,
    InlineImage,
    ProviderError,
)
from app.quality import ImageQualityReviewer, QualityReviewRequest


def png_bytes() -> bytes:
    stream = io.BytesIO()
    Image.new("RGB", (8, 8), (100, 40, 200)).save(stream, "PNG")
    return stream.getvalue()


class Recorder:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.response

    def generate(self, **kwargs):
        return self.create(**kwargs)


def fake_client(chat=None, images=None):
    return SimpleNamespace(
        chat=SimpleNamespace(completions=chat or Recorder()),
        images=images or Recorder(),
    )


class FakeSdkError(RuntimeError):
    def __init__(self, message, status_code=None, code=None, request_id=None):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.request_id = request_id


class ArkProviderTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.settings = Settings(
            project_root=self.root,
            api_key="top-secret-key",
            agent_model="agent-model",
            image_model="image-model",
            data_dir=self.root / ".data",
            database_path=self.root / ".data" / "db.sqlite3",
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_agent_maps_multimodal_messages_tools_and_response(self):
        tool_call = SimpleNamespace(
            id="call-1",
            function=SimpleNamespace(
                name="generate_product_image",
                arguments='{"prompt":"暖色浴室","aspect_ratio":"3:4"}',
            ),
        )
        response = SimpleNamespace(
            id="chat-request-1",
            choices=[SimpleNamespace(message=SimpleNamespace(content="准备生成", tool_calls=[tool_call]))],
        )
        recorder = Recorder(response=response)
        provider = ArkAgentProvider(self.settings, fake_client(chat=recorder))
        schema = {
            "type": "function",
            "function": {
                "name": "generate_product_image",
                "parameters": {"type": "object", "properties": {}},
            },
        }
        request = AgentCompletionRequest(
            messages=(
                AgentMessage(
                    role="user",
                    content="做一张商品图",
                    images=(InlineImage(data=png_bytes(), media_type="image/png"),),
                ),
            ),
            tools=(schema,),
        )

        completion = provider.complete(request)

        call = recorder.calls[0]
        self.assertEqual(call["model"], "agent-model")
        self.assertEqual(call["tools"], [schema])
        self.assertEqual(call["tool_choice"], "auto")
        content = call["messages"][0]["content"]
        self.assertEqual(content[0], {"type": "text", "text": "做一张商品图"})
        self.assertTrue(content[1]["image_url"]["url"].startswith("data:image/png;base64,"))
        self.assertEqual(completion.text, "准备生成")
        self.assertEqual(completion.tool_calls[0].name, "generate_product_image")
        self.assertEqual(completion.tool_calls[0].arguments["aspect_ratio"], "3:4")
        self.assertEqual(completion.provider_request_id, "chat-request-1")

    def test_quality_review_uses_ark_multimodal_request_without_tool_controls(self):
        source = InlineImage(png_bytes(), "image/png")
        previous = InlineImage(b"previous", "image/png")
        style = InlineImage(b"style-reference", "image/png")
        candidate = InlineImage(b"candidate", "image/png")
        payload = {
            "passed": True, "score": 96, "summary": "已通过逐项验收", "defects": [],
            "requirement_checks": [{"requirement_id": "req-1", "status": "PASS", "evidence": "暖色背景已呈现"}],
            "preservation_checks": [
                {"code": code, "status": "PASS", "evidence": "已核对"}
                for code in ("PRODUCT_STRUCTURE", "TEXT_LOGO", "COLOR_MATERIAL", "UNREQUESTED_CHANGE")
            ],
        }
        recorder = Recorder(response={
            "id": "ark-review-1", "choices": [{"message": {"content": json.dumps(payload)}}],
        })
        reviewer = ImageQualityReviewer(ArkAgentProvider(self.settings, fake_client(chat=recorder)))

        result = reviewer.review(QualityReviewRequest(
            source=source, previous=previous, style_reference=style, candidate=candidate,
            user_request="暖色商品图", generation_prompt="合成暖色图",
            request_brief={"required_changes": [{"id": "req-1"}]},
        ))

        self.assertTrue(result.report.passed)
        self.assertEqual(result.provider_request_id, "ark-review-1")
        self.assertEqual(len(recorder.calls), 1)
        sent = recorder.calls[0]
        self.assertEqual(sent["model"], "agent-model")
        self.assertNotIn("tools", sent)
        self.assertNotIn("tool_choice", sent)
        system, user = sent["messages"]
        self.assertEqual([system["role"], user["role"]], ["system", "user"])
        self.assertIn("不得调用工具", system["content"])
        self.assertIn("req-1", user["content"][0]["text"])
        for part, image in zip(user["content"][1:], (source, previous, style, candidate)):
            self.assertEqual(part["type"], "image_url")
            prefix, encoded = part["image_url"]["url"].split(",", 1)
            self.assertEqual(prefix, "data:image/png;base64")
            self.assertEqual(base64.b64decode(encoded), image.data)
        self.assertEqual(len(user["content"]), 5)

    def test_agent_and_image_clients_use_independent_credentials_and_base_urls(self):
        settings = SimpleNamespace(
            api_key="legacy-secret",
            agent_api_key="agent-secret",
            image_api_key="image-secret",
            agent_base_url="https://ark.example/api/plan/v3",
            image_base_url="https://ark.example/api/v3",
            agent_model="agent-model",
            image_model="image-model",
        )

        with patch("arkruntime.Ark") as ark:
            ArkAgentProvider(settings).client
            self.assertEqual(
                ark.call_args.kwargs,
                {
                    "api_key": "agent-secret",
                    "base_url": "https://ark.example/api/plan/v3",
                },
            )

        with patch("arkruntime.Ark") as ark:
            ArkImageProvider(settings).client
            self.assertEqual(
                ark.call_args.kwargs,
                {
                    "api_key": "image-secret",
                    "base_url": "https://ark.example/api/v3",
                },
            )

    def test_agent_rejects_invalid_tool_json(self):
        tool_call = SimpleNamespace(
            id="call-bad",
            function=SimpleNamespace(name="bad", arguments="{not-json"),
        )
        response = SimpleNamespace(
            id="chat-bad",
            choices=[SimpleNamespace(message=SimpleNamespace(content="", tool_calls=[tool_call]))],
        )
        provider = ArkAgentProvider(self.settings, fake_client(chat=Recorder(response=response)))
        with self.assertRaises(ProviderError) as raised:
            provider.complete(AgentCompletionRequest(messages=(), tools=()))
        self.assertEqual(raised.exception.code, "INVALID_RESPONSE")

    def test_image_generation_sends_reference_data_url_and_decodes_png(self):
        encoded = base64.b64encode(png_bytes()).decode("ascii")
        response = SimpleNamespace(
            id="image-request-1", data=[SimpleNamespace(b64_json=encoded)]
        )
        recorder = Recorder(response=response)
        provider = ArkImageProvider(self.settings, fake_client(images=recorder))
        request = ImageGenerationRequest(
            prompt="暖色浴室商品图",
            source_images=(InlineImage(data=png_bytes(), media_type="image/png"),),
            size="2K",
            output_format="png",
        )

        result = provider.generate(request)

        call = recorder.calls[0]
        self.assertEqual(call["model"], "image-model")
        self.assertEqual(call["prompt"], "暖色浴室商品图")
        self.assertEqual(call["size"], "2K")
        self.assertEqual(call["response_format"], "b64_json")
        self.assertEqual(call["output_format"], "png")
        self.assertIs(call["watermark"], True)
        self.assertNotIn("n", call)
        self.assertTrue(call["image"][0].startswith("data:image/png;base64,"))
        self.assertEqual(result.data, png_bytes())
        self.assertEqual(result.media_type, "image/png")
        self.assertTrue(result.provider_ai_label)
        self.assertEqual(result.provider_request_id, "image-request-1")

    def test_image_rejects_missing_corrupt_or_non_png_data(self):
        responses = (
            SimpleNamespace(id="missing", data=[]),
            SimpleNamespace(id="bad64", data=[SimpleNamespace(b64_json="%%%")]),
            SimpleNamespace(
                id="jpeg",
                data=[SimpleNamespace(b64_json=base64.b64encode(self._jpeg()).decode("ascii"))],
            ),
        )
        for response in responses:
            with self.subTest(response=response.id):
                provider = ArkImageProvider(
                    self.settings, fake_client(images=Recorder(response=response))
                )
                with self.assertRaises(ProviderError) as raised:
                    provider.generate(ImageGenerationRequest(prompt="x"))
                self.assertEqual(raised.exception.code, "INVALID_RESPONSE")

    def test_provider_errors_are_classified_and_sanitized(self):
        cases = (
            (FakeSdkError("bad top-secret-key", 401, "Unauthorized", "r1"), "AUTHENTICATION", False),
            (FakeSdkError("slow", 429, "RateLimit", "r2"), "RATE_LIMIT", True),
            (FakeSdkError("balance empty", 400, "InsufficientBalance", "r3"), "BALANCE", False),
            (FakeSdkError("C:\\secret\\file key top-secret-key", 500, "Oops", "r4"), "PROVIDER_ERROR", True),
        )
        for error, expected_code, retryable in cases:
            with self.subTest(code=expected_code):
                provider = ArkAgentProvider(
                    self.settings, fake_client(chat=Recorder(error=error))
                )
                with self.assertRaises(ProviderError) as raised:
                    provider.complete(AgentCompletionRequest(messages=(), tools=()))
                failure = raised.exception
                self.assertEqual(failure.code, expected_code)
                self.assertEqual(failure.retryable, retryable)
                self.assertEqual(failure.request_id, error.request_id)
                self.assertNotIn("top-secret-key", str(failure))
                self.assertNotIn("C:\\secret", str(failure))

    @staticmethod
    def _jpeg() -> bytes:
        stream = io.BytesIO()
        Image.new("RGB", (4, 4)).save(stream, "JPEG")
        return stream.getvalue()


if __name__ == "__main__":
    unittest.main()
