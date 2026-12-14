import re
from typing import Literal, Optional

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile, status
from pydantic import BaseModel

from ..agent.orchestrator import explicit_edit_source
from ..repositories import RootSourceResolutionError
from ..schemas import AgentCapabilityView


router = APIRouter(prefix="/api/v1")


class SessionCreate(BaseModel):
    title: str = "新对话"


def _dump(model):
    return model.model_dump(by_alias=True)


@router.get("/capabilities/agent")
def capability(request: Request):
    settings = request.app.state.agent_settings
    agent_configured = bool(settings.agent_api_key or settings.api_key)
    image_configured = bool(settings.image_api_key or settings.api_key)
    return AgentCapabilityView(
        configured=agent_configured and image_configured,
        agent_configured=agent_configured,
        image_configured=image_configured,
        agent_model=settings.agent_model,
        image_model=settings.image_model,
        max_upload_bytes=settings.max_upload_bytes,
        max_paid_tools_per_turn=settings.max_paid_tools_per_turn,
    )


@router.post("/agent/sessions", status_code=status.HTTP_201_CREATED)
def create_session(payload: SessionCreate, request: Request):
    return request.app.state.agent_repository.create_session(payload.title)


@router.get("/agent/sessions")
def list_sessions(request: Request):
    return request.app.state.agent_repository.list_sessions()


@router.get("/agent/sessions/{session_id}")
def session_detail(session_id: str, request: Request):
    repository = request.app.state.agent_repository
    try:
        session = repository.get_session(session_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="会话不存在")
    generations = [_generation_payload(repository, item) for item in repository.list_generations(session_id)]
    return {
        "session": _dump(session),
        "messages": [_dump(item) for item in repository.list_messages(session_id)],
        "toolCalls": [_dump(item) for item in repository.list_tool_calls(session_id)],
        "generations": generations,
    }


@router.post("/agent/sessions/{session_id}/messages")
def submit_message(
    session_id: str,
    request: Request,
    content: str = Form(...),
    client_request_id: str = Form(..., alias="clientRequestId"),
    file: Optional[UploadFile] = File(None),
    mode: Literal["agent", "local_white_background"] = Form("agent"),
    style_reference: Optional[UploadFile] = File(None, alias="styleReference"),
    generation_action: Optional[Literal["edit", "retry"]] = Form(None, alias="generationAction"),
    target_generation_id: Optional[str] = Form(None, alias="targetGenerationId"),
):
    settings = request.app.state.agent_settings
    local_white_background = mode == "local_white_background"
    repository = request.app.state.agent_repository
    try:
        repository.get_session(session_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="会话不存在")
    target = (generation_action, target_generation_id) if generation_action and target_generation_id else None

    def prepare_uploads():
        if not local_white_background and not (settings.agent_api_key or settings.api_key):
            raise HTTPException(status_code=503, detail="火山方舟尚未配置，无法执行真实智能体。")
        if bool(generation_action) != bool(target_generation_id):
            raise HTTPException(status_code=400, detail="请选择要操作的图片任务。")
        if target and (local_white_background or file is not None or style_reference is not None):
            raise HTTPException(status_code=400, detail="修改或重试已选任务时，请直接描述要求。")
        if (not local_white_background and target is None and style_reference is None
                and explicit_edit_source(content) is None
                and re.search(r"生成|制作|出图|重做|做一张", content)
                and re.search(r"风格参考图|(?:借鉴|照着|按照|沿用|按)\s*参考图", content)
                and not re.search(r"(?:不需要|不用|不要用|不使用)\s*(?:风格)?参考图", content)):
            raise HTTPException(status_code=400, detail="这次描述要求参考版式，请在「风格参考图」上传参考图，并同时上传「商品图」。")
        if style_reference is not None and (local_white_background or file is None):
            raise HTTPException(status_code=400, detail="带参考图生成时，请同时上传商品图并使用对话生图。")
        if local_white_background and (
            file is None or (file.content_type or "").split(";", 1)[0].strip().lower() != "image/png"
        ):
            raise HTTPException(status_code=400, detail="本地白底需要上传已抠出商品的透明底 PNG。")
        if file is None:
            return None, None
        files = [(file.filename or "upload", file.content_type or "application/octet-stream", file.file)]
        if style_reference is not None:
            files.append((style_reference.filename or "reference", style_reference.content_type or "application/octet-stream", style_reference.file))
        assets = request.app.state.media_store.save_uploads(session_id, files)
        return assets[0], assets[1] if len(assets) > 1 else None

    try:
        result = request.app.state.agent_orchestrator.submit_message(
            session_id, content, client_request_id, local_white_background=local_white_background,
            generation_target=target, prepare_uploads=prepare_uploads,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    return {
        "userMessage": _dump(result.user_message),
        "assistantMessage": _dump(result.assistant_message),
        "toolCalls": [_dump(item) for item in result.tool_calls],
        "generation": _generation_payload(repository, result.generation)
        if result.generation
        else None,
    }


def _generation_payload(repository, generation):
    payload = _dump(generation)
    if generation.quality_source == "LEGACY" and generation.status in ("COMPLETED", "FAILED"):
        try:
            payload["rootSourceAssetId"] = repository.resolve_root_source_asset_id(generation.id)
        except RootSourceResolutionError:
            payload["rootSourceAssetId"] = None
    payload["requestBrief"] = _request_brief_payload(generation.request_brief)
    payload["outputAsset"] = None
    payload["deliverable"] = False
    if generation.output_asset_id:
        try:
            output = repository.get_asset(generation.output_asset_id)
            if output.session_id == generation.session_id:
                payload["outputAsset"] = _dump(output)
                payload["deliverable"] = repository.is_deliverable_asset(output.id, generation.session_id)
        except KeyError:
            pass
    if not payload["deliverable"]:
        payload["design"] = None
        payload["humanAdoptedAt"] = None
    attempts = repository.list_generation_attempts(generation.id)
    payload["attempts"] = [
        {
            "id": item["id"],
            "attemptNumber": item["attempt_number"],
            "inputAssetId": item["input_asset_id"],
            "outputAssetId": item["output_asset_id"],
            "prompt": item["prompt"],
            "providerRequestId": item["provider_request_id"],
            "status": item["status"],
            "createdAt": item["created_at"],
            "completedAt": item["completed_at"],
        }
        for item in attempts
    ]
    attempt_numbers = {item["id"]: item["attempt_number"] for item in attempts}
    reviews = [
        _quality_review_payload(review, attempt_numbers.get(review["attempt_id"]))
        for review in repository.list_quality_reviews(generation.id)
    ]
    payload["qualityReviews"] = reviews
    payload["qualityReview"] = reviews[-1] if reviews else None
    return payload


def _request_brief_payload(brief):
    if brief is None:
        return None
    payload = {
        "requiredChanges": [
            {
                "id": item.get("id"),
                "category": item.get("category"),
                "label": item.get("label"),
                "instruction": item.get("instruction"),
                "acceptanceCriteria": item.get("acceptance_criteria"),
            }
            for item in brief.get("required_changes", [])
        ],
        "preserveRules": list(brief.get("preserve_rules", [])),
        "forbiddenChanges": list(brief.get("forbidden_changes", [])),
        "aspectRatio": brief.get("aspect_ratio"),
    }
    if brief.get("style_reference_asset_id") is not None:
        payload["styleReferenceAssetId"] = brief["style_reference_asset_id"]
    return payload


def _quality_review_payload(review, attempt_number):
    return {
        "id": review["id"],
        "attemptId": review["attempt_id"],
        "attemptNumber": attempt_number,
        "verdict": review["verdict"],
        "score": review["score"],
        "requirementChecks": [
            {
                "requirementId": item.get("requirement_id"),
                "status": item.get("status"),
                "evidence": item.get("evidence"),
            }
            for item in review["requirement_checks"]
        ],
        "preservationChecks": [
            {
                "code": item.get("code"),
                "status": item.get("status"),
                "evidence": item.get("evidence"),
            }
            for item in review["preservation_checks"]
        ],
        "defects": [
            {
                "code": defect.get("code"),
                "severity": defect.get("severity"),
                "region": defect.get("region"),
                "evidence": defect.get("evidence"),
                "repairInstruction": defect.get("repair_instruction"),
            }
            for defect in review["defects"]
        ],
        "summary": review["summary"],
        "reviewerRequestId": review["reviewer_request_id"],
        "createdAt": review["created_at"],
    }
