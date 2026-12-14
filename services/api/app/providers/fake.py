import io
import re

from PIL import Image, ImageDraw

from .base import AgentCompletion, AgentToolCall, GeneratedImage
from ..quality import TestImageQualityReviewer


class TestAgentProvider:
    """Deterministic local provider enabled only by CREATION_ENGINE_TEST_MODE=1."""

    def complete(self, request):
        if request.messages[-1].role == "tool":
            return AgentCompletion("本地测试任务已创建。")
        user = next(message for message in reversed(request.messages) if message.role == "user")
        retry_match = re.search(r"选择重试目标 generation_id=([0-9a-f-]+)", user.content)
        if retry_match:
            return AgentCompletion("", (AgentToolCall(
                "fake-retry", "retry_generation", {"generation_id": retry_match.group(1)},
            ),))
        generation_match = re.search(r"generation_id[=:：]\s*([0-9a-f-]+)", user.content)
        if generation_match:
            return AgentCompletion("", (AgentToolCall(
                "fake-edit", "edit_previous_image",
                {"source_generation_id": generation_match.group(1), "instruction": "背景改为柔和冷色，保持商品不变", "aspect_ratio": "3:4"},
            ),))
        asset_match = re.search(r"附件资源ID：([0-9a-f-]+)", user.content)
        if asset_match:
            return AgentCompletion("", (AgentToolCall(
                "fake-generate", "generate_product_image",
                {"input_asset_id": asset_match.group(1), "prompt": "本地假 Provider 商品场景图", "aspect_ratio": "3:4"},
            ),))
        return AgentCompletion("请上传商品图后再开始生成。")


class TestImageProvider:
    """Creates a valid local PNG and never contacts Ark."""

    def generate(self, request):
        stream = io.BytesIO()
        image = Image.new("RGB", (768, 1024), (239, 235, 250))
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((160, 170, 608, 850), radius=40, fill=(255, 255, 255), outline=(116, 86, 210), width=8)
        draw.rectangle((240, 280, 528, 720), fill=(198, 183, 241))
        image.save(stream, "PNG")
        return GeneratedImage(stream.getvalue(), "image/png", "local-test-image")
