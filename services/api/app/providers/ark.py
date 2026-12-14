import base64
import binascii
import io
import json
from typing import Any, Dict, Iterable, Optional

from PIL import Image, UnidentifiedImageError

from ..config import Settings
from ..diagnostics import redact_error_message
from .base import (
    AgentCompletion,
    AgentCompletionRequest,
    AgentMessage,
    AgentToolCall,
    GeneratedImage,
    ImageGenerationRequest,
    ProviderError,
)


ARK_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"


def _read(value: Any, name: str, default: Any = None) -> Any:
    if isinstance(value, dict):
        return value.get(name, default)
    return getattr(value, name, default)


def _data_url(data: bytes, media_type: str) -> str:
    encoded = base64.b64encode(data).decode("ascii")
    return f"data:{media_type};base64,{encoded}"


def _provider_error(error: Exception, api_key: str) -> ProviderError:
    status_code = _read(error, "status_code")
    raw_code = str(_read(error, "code", "") or "")
    request_id = _read(error, "request_id")
    normalized = raw_code.lower()
    if status_code == 401 or "auth" in normalized or "unauthorized" in normalized:
        code = "AUTHENTICATION"
    elif status_code == 403 or "permission" in normalized or "forbidden" in normalized:
        code = "PERMISSION"
    elif status_code == 429 or "ratelimit" in normalized or "rate_limit" in normalized:
        code = "RATE_LIMIT"
    elif "balance" in normalized or "insufficient" in normalized or "quota" in normalized:
        code = "BALANCE"
    else:
        code = "PROVIDER_ERROR"
    retryable = status_code == 429 or (isinstance(status_code, int) and status_code >= 500)
    return ProviderError(
        code=code,
        message=redact_error_message(str(error) or "方舟服务调用失败。", (api_key,)),
        request_id=request_id,
        retryable=retryable,
    )


class _ArkProvider:
    def __init__(
        self,
        settings: Settings,
        client: Any = None,
        *,
        api_key: str,
        base_url: str,
    ):
        self.settings = settings
        self._client = client
        self.api_key = api_key
        self.base_url = base_url

    @property
    def client(self) -> Any:
        if self._client is None:
            if not self.api_key:
                raise ProviderError("UNCONFIGURED", "火山方舟尚未配置。")
            try:
                from arkruntime import Ark
            except ImportError as error:
                raise ProviderError("UNCONFIGURED", "火山方舟 SDK 尚未安装。") from error
            self._client = Ark(api_key=self.api_key, base_url=self.base_url)
        return self._client


class ArkAgentProvider(_ArkProvider):
    def __init__(self, settings: Settings, client: Any = None):
        super().__init__(
            settings,
            client,
            api_key=getattr(settings, "agent_api_key", "") or settings.api_key,
            base_url=getattr(settings, "agent_base_url", "") or ARK_BASE_URL,
        )

    def complete(self, request: AgentCompletionRequest) -> AgentCompletion:
        try:
            arguments: Dict[str, Any] = {
                "model": self.settings.agent_model,
                "messages": [self._message_payload(message) for message in request.messages],
            }
            if request.tools:
                arguments.update(tools=list(request.tools), tool_choice="auto")
            response = self.client.chat.completions.create(**arguments)
        except ProviderError:
            raise
        except Exception as error:
            raise _provider_error(error, self.api_key) from error

        choices = _read(response, "choices", []) or []
        if not choices:
            raise ProviderError("INVALID_RESPONSE", "方舟 Agent 未返回有效回复。", _read(response, "id"))
        message = _read(choices[0], "message")
        calls = []
        for call in _read(message, "tool_calls", []) or []:
            function = _read(call, "function")
            raw_arguments = _read(function, "arguments", "{}")
            try:
                arguments = json.loads(raw_arguments) if isinstance(raw_arguments, str) else dict(raw_arguments)
            except (TypeError, ValueError, json.JSONDecodeError) as error:
                raise ProviderError(
                    "INVALID_RESPONSE",
                    "方舟 Agent 返回了无效的工具参数。",
                    _read(response, "id"),
                ) from error
            if not isinstance(arguments, dict):
                raise ProviderError("INVALID_RESPONSE", "方舟 Agent 工具参数必须是对象。", _read(response, "id"))
            calls.append(
                AgentToolCall(
                    id=str(_read(call, "id", "")),
                    name=str(_read(function, "name", "")),
                    arguments=arguments,
                )
            )
        content = _read(message, "content", "") or ""
        if isinstance(content, list):
            content = "".join(str(_read(part, "text", "")) for part in content)
        observations = _read(message, "learning_observations", ()) or ()
        return AgentCompletion(
            text=str(content),
            tool_calls=tuple(calls),
            learning_observations=tuple(dict(item) for item in observations if isinstance(item, dict)),
            provider_request_id=_read(response, "id") or _read(response, "request_id"),
        )

    @staticmethod
    def _message_payload(message: AgentMessage) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"role": message.role}
        if message.images:
            content = [{"type": "text", "text": message.content}]
            content.extend(
                {"type": "image_url", "image_url": {"url": _data_url(image.data, image.media_type)}}
                for image in message.images
            )
            payload["content"] = content
        else:
            payload["content"] = message.content
        if message.tool_call_id:
            payload["tool_call_id"] = message.tool_call_id
        if message.tool_calls:
            payload["tool_calls"] = list(message.tool_calls)
        return payload


class ArkImageProvider(_ArkProvider):
    adds_ai_label = True
    def __init__(self, settings: Settings, client: Any = None):
        super().__init__(
            settings,
            client,
            api_key=getattr(settings, "image_api_key", "") or settings.api_key,
            base_url=getattr(settings, "image_base_url", "") or ARK_BASE_URL,
        )

    def generate(self, request: ImageGenerationRequest) -> GeneratedImage:
        arguments: Dict[str, Any] = {
            "model": self.settings.image_model,
            "prompt": request.prompt,
            "size": request.size,
            "response_format": "b64_json",
            "output_format": request.output_format,
            "watermark": True,
        }
        if request.source_images:
            arguments["image"] = [
                _data_url(image.data, image.media_type) for image in request.source_images
            ]
        try:
            response = self.client.images.generate(**arguments)
        except ProviderError:
            raise
        except Exception as error:
            raise _provider_error(error, self.api_key) from error

        request_id = _read(response, "id") or _read(response, "request_id")
        data_items = _read(response, "data", []) or []
        encoded = _read(data_items[0], "b64_json") if data_items else None
        if not encoded:
            raise ProviderError("INVALID_RESPONSE", "Seedream 未返回图片数据。", request_id)
        try:
            decoded = base64.b64decode(encoded, validate=True)
            with Image.open(io.BytesIO(decoded)) as image:
                image_format = (image.format or "").upper()
                image.verify()
            if image_format != "PNG":
                raise ValueError("expected PNG")
        except (binascii.Error, UnidentifiedImageError, OSError, ValueError) as error:
            raise ProviderError("INVALID_RESPONSE", "Seedream 返回的图片数据无效。", request_id) from error
        return GeneratedImage(
            data=decoded,
            media_type="image/png",
            provider_request_id=request_id,
            provider_ai_label=True,
        )
