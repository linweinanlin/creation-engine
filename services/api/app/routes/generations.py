from typing import Optional

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from PIL import Image

from ..promotion_layout import extract_promotion_layout
from ..request_briefs import requested_aspect_ratio
from .agent import _generation_payload


router = APIRouter(prefix="/api/v1/generations")

class PromotionPreviewRequest(BaseModel):
    text: str = Field(min_length=1, max_length=12000)


class AdoptionRequest(BaseModel):
    adopted: bool


@router.post("/promotion-layout/preview")
def preview_promotion_layout(payload: PromotionPreviewRequest):
    try:
        layout = extract_promotion_layout(payload.text)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error))
    if layout is None:
        raise HTTPException(status_code=422, detail="请描述一张促销主图。")
    return {
        "aspectRatio": requested_aspect_ratio(payload.text) or "1:1",
        "productPercent": layout.product_percent, "footerPercent": layout.footer_percent,
        "title": layout.title, "price": layout.price, "activity": layout.activity,
        "borderColor": layout.border_color, "footerColor": layout.footer_color, "accentColor": layout.accent_color,
        "showPlatform": layout.show_platform,
    }


@router.get("")
def list_generations(request: Request, session_id: Optional[str] = Query(None, alias="sessionId")):
    repository = request.app.state.agent_repository
    return [
        _generation_payload(repository, item)
        for item in repository.list_generations(session_id)
    ]


@router.get("/{generation_id}")
def get_generation(
    generation_id: str, request: Request, include_dimensions: bool = Query(False, alias="includeDimensions"),
):
    repository = request.app.state.agent_repository
    try:
        generation = repository.get_generation(generation_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="生图任务不存在")
    payload = _generation_payload(repository, generation)
    output = payload["outputAsset"]
    if include_dimensions and output:
        try:
            path = request.app.state.media_store.resolve_registered(output["opaqueName"])
            with Image.open(path) as image:
                width, height = image.size
                if image.getexif().get(274) in (5, 6, 7, 8):
                    width, height = height, width
                payload["outputSize"] = {"width": width, "height": height}
        except (OSError, ValueError, KeyError):
            pass
    return payload


@router.post("/{generation_id}/retry-quality", status_code=202)
def retry_quality(generation_id: str, request: Request):
    try:
        generation = request.app.state.generation_service.retry_quality(generation_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="生图任务不存在")
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error))
    return _generation_payload(request.app.state.agent_repository, generation)


@router.put("/{generation_id}/adoption")
def adopt_generation(generation_id: str, payload: AdoptionRequest, request: Request):
    repository = request.app.state.agent_repository
    try:
        generation = repository.set_generation_adoption(generation_id, payload.adopted)
    except KeyError:
        raise HTTPException(404, detail="生图任务不存在。")
    except ValueError as error:
        raise HTTPException(409, detail=str(error))
    return _generation_payload(repository, generation)
