from dataclasses import dataclass, field
from typing import Any, Dict, Mapping, Optional, Protocol, Sequence, Tuple


@dataclass(frozen=True)
class InlineImage:
    data: bytes
    media_type: str


@dataclass(frozen=True)
class AgentMessage:
    role: str
    content: str
    images: Tuple[InlineImage, ...] = ()
    tool_call_id: Optional[str] = None
    tool_calls: Tuple[Mapping[str, Any], ...] = ()


@dataclass(frozen=True)
class AgentCompletionRequest:
    messages: Tuple[AgentMessage, ...]
    tools: Tuple[Mapping[str, Any], ...]


@dataclass(frozen=True)
class AgentToolCall:
    id: str
    name: str
    arguments: Dict[str, Any]


@dataclass(frozen=True)
class AgentCompletion:
    text: str
    tool_calls: Tuple[AgentToolCall, ...] = ()
    learning_observations: Tuple[Dict[str, Any], ...] = ()
    provider_request_id: Optional[str] = None


@dataclass(frozen=True)
class ImageGenerationRequest:
    prompt: str
    source_images: Tuple[InlineImage, ...] = ()
    size: str = "2K"
    output_format: str = "png"


@dataclass(frozen=True)
class GeneratedImage:
    data: bytes
    media_type: str
    provider_request_id: Optional[str] = None
    provider_ai_label: bool = False


class ProviderError(RuntimeError):
    def __init__(
        self,
        code: str,
        message: str,
        request_id: Optional[str] = None,
        retryable: bool = False,
    ):
        super().__init__(message)
        self.code = code
        self.request_id = request_id
        self.retryable = retryable


class AgentProvider(Protocol):
    def complete(self, request: AgentCompletionRequest) -> AgentCompletion:
        ...


class ImageProvider(Protocol):
    def generate(self, request: ImageGenerationRequest) -> GeneratedImage:
        ...
