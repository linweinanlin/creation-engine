from typing import Any, Dict, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


def _camel(value: str) -> str:
    head, *tail = value.split("_")
    return head + "".join(part.capitalize() for part in tail)


class ApiView(BaseModel):
    model_config = ConfigDict(alias_generator=_camel, populate_by_name=True, from_attributes=True)


class SessionView(ApiView):
    id: str
    title: str
    created_at: str
    updated_at: str


class MessageView(ApiView):
    id: str
    session_id: str
    role: str
    content: str
    client_request_id: Optional[str] = None
    skill_version: Optional[str] = None
    created_at: str


class AssetView(ApiView):
    id: str
    session_id: str
    kind: str
    media_type: str
    original_name: Optional[str] = None
    opaque_name: str
    size_bytes: int
    created_at: str


class ToolCallView(ApiView):
    id: str
    session_id: str
    message_id: str
    tool_name: str
    arguments: Dict[str, Any] = Field(default_factory=dict)
    result: Optional[Dict[str, Any]] = None
    status: str
    created_at: str
    completed_at: Optional[str] = None


class GenerationView(ApiView):
    id: str
    session_id: str
    tool_call_id: str
    source_asset_id: str
    root_source_asset_id: Optional[str] = None
    parent_generation_id: Optional[str] = None
    request_brief: Optional[Dict[str, Any]] = None
    design: Optional[Dict[str, Any]] = None
    prompt: str
    status: str
    model: str
    aspect_ratio: str
    size: str
    output_format: str
    output_asset_id: Optional[str] = None
    human_adopted_at: Optional[str] = None
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    provider_request_id: Optional[str] = None
    skill_version: Optional[str] = None
    quality_source: Literal["MODEL", "LOCAL", "LEGACY"] = "LEGACY"
    quality_status: str = "UNREVIEWED"
    quality_score: Optional[int] = None
    attempt_count: int = 0
    quality_retry_count: int = 0
    created_at: str
    updated_at: str
    completed_at: Optional[str] = None


class AgentCapabilityView(ApiView):
    configured: bool
    agent_configured: bool
    image_configured: bool
    agent_model: str
    image_model: str
    max_upload_bytes: int
    max_paid_tools_per_turn: int

