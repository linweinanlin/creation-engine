from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from ..media import MediaValidationError


router = APIRouter()


@router.get("/media/{opaque_name}")
def get_media(opaque_name: str, request: Request, download: bool = False, draft: bool = False):
    repository = request.app.state.agent_repository
    try:
        asset = repository.get_asset_by_opaque_name(opaque_name)
        path = request.app.state.media_store.resolve_registered(opaque_name)
    except (KeyError, MediaValidationError):
        raise HTTPException(status_code=404, detail="媒体不存在")
    filename = asset.original_name or asset.opaque_name
    if download:
        if draft and repository.is_draft_asset(asset.id, asset.session_id):
            filename = "草稿-" + filename
        elif not repository.is_deliverable_asset(asset.id, asset.session_id):
            raise HTTPException(status_code=409, detail="这张图片可以下载为草稿，正式交付需完成质检或人工确认。")
    return FileResponse(
        path,
        media_type=asset.media_type,
        filename=filename,
        content_disposition_type="attachment" if download else "inline",
    )
