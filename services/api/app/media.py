import os
import tempfile
from contextlib import ExitStack
from pathlib import Path, PurePath
from typing import BinaryIO, List, Optional, Tuple
from uuid import uuid4

from PIL import Image, UnidentifiedImageError

from .config import Settings
from .repositories import AgentRepository
from .schemas import AssetView


class MediaValidationError(ValueError):
    pass


_FORMATS = {
    "PNG": ("image/png", ".png"),
    "JPEG": ("image/jpeg", ".jpg"),
    "WEBP": ("image/webp", ".webp"),
}
_EXTENSIONS = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}


class MediaStore:
    def __init__(self, settings: Settings, repository: AgentRepository):
        self.settings = settings
        self.repository = repository
        self.media_dir = settings.data_dir / "media"
        self.media_dir.mkdir(parents=True, exist_ok=True)

    def save_upload(
        self,
        session_id: str,
        filename: str,
        content_type: str,
        stream: BinaryIO,
    ) -> AssetView:
        return self.save_uploads(session_id, [(filename, content_type, stream)])[0]

    def save_uploads(self, session_id: str, uploads: List[Tuple[str, str, BinaryIO]]) -> List[AssetView]:
        sources = []
        for filename, content_type, stream in uploads:
            safe_name = PurePath(filename.replace("\\", "/")).name
            expected_type = _EXTENSIONS.get(Path(safe_name).suffix.lower())
            normalized_type = content_type.split(";", 1)[0].strip().lower()
            if not safe_name or expected_type is None or normalized_type != expected_type:
                raise MediaValidationError("仅支持扩展名与类型一致的 JPEG、PNG 或 WebP 图片。")
            sources.append(("UPLOAD", safe_name, normalized_type, stream))
        return self._save(session_id, sources)

    def save_generated(self, session_id: str, data: bytes, media_type: str) -> AssetView:
        return self._save(session_id, [("GENERATION", None, media_type.strip().lower(), _BytesReader(data))])[0]

    def resolve_registered(self, opaque_name: str) -> Path:
        if not opaque_name or Path(opaque_name).name != opaque_name or "/" in opaque_name or "\\" in opaque_name:
            raise MediaValidationError("媒体标识无效。")
        asset = self.repository.get_asset_by_opaque_name(opaque_name)
        candidate = (self.media_dir / asset.opaque_name).resolve()
        if candidate.parent != self.media_dir.resolve() or not candidate.is_file():
            raise KeyError(opaque_name)
        return candidate

    def _save(
        self,
        session_id: str,
        sources: List[Tuple[str, Optional[str], str, BinaryIO]],
    ) -> List[AssetView]:
        with ExitStack() as temporary, ExitStack() as rollback:
            staged = []
            records = []
            for kind, original_name, claimed_type, stream in sources:
                path, opaque_name, size_bytes = self._stage(temporary, stream, claimed_type)
                staged.append((path, self.media_dir / opaque_name))
                records.append((kind, claimed_type, original_name, opaque_name, size_bytes))
            for path, final_path in staged:
                os.replace(path, final_path)
                rollback.callback(final_path.unlink, missing_ok=True)
            assets = self.repository.create_assets(session_id, records)
            rollback.pop_all()
            return assets

    def _stage(self, temporary: ExitStack, stream: BinaryIO, claimed_type: str) -> Tuple[Path, str, int]:
        if claimed_type not in set(_EXTENSIONS.values()):
            raise MediaValidationError("仅支持 JPEG、PNG 或 WebP 图片。")

        descriptor, temporary_name = tempfile.mkstemp(prefix="upload-", suffix=".tmp", dir=str(self.media_dir))
        temporary_path = Path(temporary_name)
        temporary.callback(temporary_path.unlink, missing_ok=True)
        size_bytes = 0
        with os.fdopen(descriptor, "wb") as destination:
            while True:
                chunk = stream.read(1024 * 1024)
                if not chunk:
                    break
                size_bytes += len(chunk)
                if size_bytes > self.settings.max_upload_bytes:
                    raise MediaValidationError("图片不能超过 30MB。")
                destination.write(chunk)
            destination.flush()
            os.fsync(destination.fileno())

        if size_bytes == 0:
            raise MediaValidationError("图片不能为空。")
        try:
            with Image.open(temporary_path) as image:
                image_format = (image.format or "").upper()
                image.verify()
        except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as error:
            raise MediaValidationError("图片无法解码或文件已损坏。") from error

        detected = _FORMATS.get(image_format)
        if detected is None or detected[0] != claimed_type:
            raise MediaValidationError("图片内容与声明的文件类型不一致。")
        return temporary_path, f"{uuid4().hex}{detected[1]}", size_bytes


class _BytesReader:
    def __init__(self, data: bytes):
        self._data = data
        self._offset = 0

    def read(self, size: int = -1) -> bytes:
        if size < 0:
            size = len(self._data) - self._offset
        start = self._offset
        self._offset = min(len(self._data), self._offset + size)
        return self._data[start : self._offset]
