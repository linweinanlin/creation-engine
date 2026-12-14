from ipaddress import ip_address
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, File, Form, HTTPException, Request, UploadFile
from PIL import Image
from pydantic import BaseModel, SecretStr

from ..media import MediaValidationError


router = APIRouter(prefix="/api/v1/designkit")
_LOCAL_ORIGINS = {"http://localhost:3000", "http://127.0.0.1:3000"}


def _require_workspace_origin(request: Request, *, required: bool = False):
    try:
        address = ip_address(request.client.host) if request.client else None
        is_local = address is not None and address.is_loopback
    except ValueError:
        is_local = False
    origins = request.headers.getlist("origin")
    permitted_origin = len(origins) == 1 and origins[0] in _LOCAL_ORIGINS
    if not is_local or ((required or origins) and not permitted_origin):
        raise HTTPException(403, detail="请从本机造物引擎页面操作。")


class TokenInput(BaseModel):
    token: SecretStr


class AdoptionInput(BaseModel):
    adopted: bool


@router.get("/capability")
def capability(request: Request):
    provider = request.app.state.designkit_suites.provider
    return {"configured": provider.configured, "tokenSource": provider.token_source}


@router.post("/token")
def set_token(payload: TokenInput, request: Request):
    _require_workspace_origin(request, required=True)
    token = payload.token.get_secret_value().strip()
    if not 8 <= len(token) <= 512 or any(not 32 < ord(character) < 127 for character in token):
        raise HTTPException(422, detail="请粘贴从美图开发者页面获取的 Token。")
    request.app.state.designkit_suites.provider.set_runtime_token(token)
    return capability(request)


@router.get("/suites")
def list_suites(request: Request):
    return request.app.state.designkit_suites.list()


@router.post("/suites", status_code=202)
def create_suite(
    request: Request, background: BackgroundTasks,
    file: UploadFile = File(...),
    request_id: UUID = Form(..., alias="requestId"),
    description: str = Form(..., min_length=1, max_length=2000),
    platform: Literal["taobao", "pinduoduo", "tiktok_shop", "amazon", "temu"] = Form("taobao"),
    market: Literal["CN", "US", "JP", "ES", "RU"] = Form("CN"),
    language: Literal["Chinese", "English", "Japanese", "Spanish", "Russian"] = Form("Chinese"),
    aspect_ratio: Literal["1:1", "3:4", "9:16", "16:9"] = Form("1:1", alias="aspectRatio"),
):
    _require_workspace_origin(request, required=True)
    service = request.app.state.designkit_suites
    if not service.provider.configured:
        raise HTTPException(503, detail="请先设置美图 API Token。页面填写的 Token 在服务重启后需要重新填写。")
    if not description.strip():
        raise HTTPException(422, detail="请填写商品信息、已确认的卖点和想要的风格。")
    try:
        suite, created = service.create(str(request_id), {
            "description": description.strip(), "platform": platform, "market": market,
            "language": language, "aspectRatio": aspect_ratio,
        }, file)
    except MediaValidationError as error:
        raise HTTPException(400, detail=str(error))
    if created:
        background.add_task(service.submit, suite["id"])
    return suite


@router.get("/suites/{job_id}")
def get_suite(job_id: UUID, request: Request):
    try:
        return request.app.state.designkit_suites.get(str(job_id))
    except KeyError:
        raise HTTPException(404, detail="美图套图任务不存在。")


@router.post("/suites/{job_id}/refresh")
def refresh_suite(job_id: UUID, request: Request):
    _require_workspace_origin(request, required=True)
    try:
        return request.app.state.designkit_suites.refresh(str(job_id))
    except KeyError:
        raise HTTPException(404, detail="美图套图任务不存在。")


@router.put("/suites/{job_id}/items/{item_id}/adoption")
def adopt_image(job_id: UUID, item_id: UUID, payload: AdoptionInput, request: Request):
    _require_workspace_origin(request, required=True)
    try:
        return request.app.state.designkit_suites.set_adopted(str(job_id), str(item_id), payload.adopted)
    except KeyError:
        raise HTTPException(404, detail="这张套图不存在。")


@router.get("/suites/{job_id}/items/{item_id}")
def get_image(job_id: UUID, item_id: UUID, request: Request):
    try:
        suite = request.app.state.designkit_suites.get(str(job_id))
        item = next(item for item in suite["items"] if item["id"] == str(item_id))
        path = request.app.state.media_store.resolve_registered(item["opaqueName"])
        with Image.open(path) as image:
            width, height = image.size
            if image.getexif().get(274) in (5, 6, 7, 8):
                width, height = height, width
        return {**item, "width": width, "height": height}
    except (KeyError, StopIteration, OSError, MediaValidationError):
        raise HTTPException(404, detail="这张套图不存在或无法读取。")
