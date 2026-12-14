import io
import json
from dataclasses import dataclass
from typing import Optional, Tuple
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from PIL import Image, UnidentifiedImageError

from .base import GeneratedImage


ORIGIN = "https://www.designkit.cn"
API = "https://openclaw-designkit-api.meitu.com"
MAX_IMAGE_BYTES = 30 * 1024 * 1024
_MIME_TYPES = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}
_MEDIA_DOMAINS = ("meitu.com", "meitudata.com", "meitucdn.com", "qiniup.com", "qbox.me")
_FAILED_STATUSES = {"failed", "error", "cancelled", "canceled"}
UNSUCCESSFUL_BATCH_STATUSES = _FAILED_STATUSES | {"partial"}
_TERMINAL_STATUSES = UNSUCCESSFUL_BATCH_STATUSES | {"completed", "succeeded"}


class DesignKitError(RuntimeError):
    def __init__(self, message: str, *, ambiguous: bool = False):
        super().__init__(message)
        self.ambiguous = ambiguous


@dataclass(frozen=True)
class DesignKitImage:
    slot: str
    label: str
    url: Optional[str]
    failed: bool = False
    legacy_slot: Optional[str] = None


@dataclass(frozen=True)
class DesignKitPoll:
    images: Tuple[DesignKitImage, ...] = ()
    expected_total: Optional[int] = None
    terminal_status: Optional[str] = None


def _media_url(url) -> str:
    if not isinstance(url, str):
        raise DesignKitError("美图返回的图片地址无效。")
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").rstrip(".").lower()
        valid = (
            parts.scheme == "https" and parts.port in (None, 443) and not parts.username
            and not parts.password and any(host == suffix or host.endswith("." + suffix) for suffix in _MEDIA_DOMAINS)
        )
    except ValueError:
        valid = False
    if not valid:
        raise DesignKitError("美图返回了未识别的媒体地址，请在美图官网查看成图。")
    return url


class DesignKitProvider:
    """The public DesignKit ecommerce-product-kit API."""

    def __init__(self, token: str = "", http: Optional[httpx.Client] = None):
        self.token = token.strip()
        self._token_source = "environment"
        self.http = http or httpx.Client(timeout=35, follow_redirects=False)

    @property
    def configured(self) -> bool:
        return bool(self.token)

    @property
    def token_source(self) -> Optional[str]:
        return self._token_source if self.configured else None

    def set_runtime_token(self, token: str) -> None:
        self.token = token
        self._token_source = "runtime"

    def _api(self, method: str, path: str, *, params=None, body=None, submitting=False):
        if not self.token:
            raise DesignKitError("请先在美图套图页面设置 Token。页面填写的 Token 在服务重启后需要重新填写。")
        query = {
            "client_id": "2288866677", "client_language": "zh-Hans", "channel": "",
            "country_code": "CN", "ts_random_id": str(uuid4()), "client_source": "pc",
            "client_timezone": "Asia/Shanghai", "operate_source": "web",
        }
        query.update(params or {})
        headers = {"X-Openclaw-AK": self.token, "Origin": ORIGIN, "Referer": ORIGIN + "/product-kit/",
                   "Accept": "application/json"}
        try:
            response = self.http.request(method, API + path, params=query, json=body, headers=headers)
        except httpx.RequestError:
            raise DesignKitError("连接美图服务失败。", ambiguous=submitting) from None
        if response.status_code in (401, 403):
            raise DesignKitError("美图 Token 未通过认证，请检查当前账号的 Token。")
        if response.status_code == 429:
            raise DesignKitError("美图服务当前请求较多，请稍后查看任务。")
        if not response.is_success:
            raise DesignKitError("美图服务返回异常状态。", ambiguous=submitting and response.status_code >= 500)
        try:
            data = response.json()
        except ValueError:
            raise DesignKitError("美图返回了无法读取的任务信息。", ambiguous=submitting) from None
        if not isinstance(data, dict):
            raise DesignKitError("美图返回了无法读取的任务信息。", ambiguous=submitting)
        if data.get("code", 0) not in (0, "0"):
            raise DesignKitError("美图未接受请求，请检查 Token、美图账户状态和生成设置。")
        return data

    def upload(self, data: bytes, media_type: str) -> str:
        signed = self._api("GET", "/maat/getsign", params={"type": "openclaw"})
        headers = {"Origin": ORIGIN, "Referer": ORIGIN + "/editor/"}
        try:
            policy = self.http.get(_media_url(signed["data"]["upload_url"]), headers=headers)
            policy.raise_for_status()
            entry = policy.json()[0]
            target = entry[entry["order"][0]]
            filename = "product" + {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}[media_type]
            uploaded = self.http.post(
                _media_url(target["url"]).rstrip("/") + "/", headers=headers,
                data={"token": target["token"], "key": target["key"], "fname": filename},
                files={"file": (filename, data, media_type)},
            )
            uploaded.raise_for_status()
            return _media_url(uploaded.json().get("data") or target.get("data"))
        except (httpx.HTTPError, KeyError, ValueError, TypeError, IndexError, AttributeError):
            raise DesignKitError("商品图上传美图失败，请更换图片或稍后再试。") from None

    def submit(self, image_url: str, options: dict, transfer_id: str) -> str:
        body = {
            "image_urls": [_media_url(image_url)], "style_name": "", "product_info": options["description"],
            "aspect_ratio": options["aspectRatio"], "language": options["language"],
            "platform": options["platform"], "market": options["market"], "is_pro": True,
        }
        body["burial_point"] = json.dumps({
            "first_func": "product_kit", "page_name": "commerce", "target_platform": options["platform"],
            "target_market": options["market"], "language": options["language"], "proportion": options["aspectRatio"],
            "fileName": "openclaw", "productInfo": options["description"], "core_point_type": "customize", "is_pro": True,
        }, ensure_ascii=False)
        response = self._api(
            "POST", "/v1/hackathon/ai_product/task_submit", params={"transfer_id": transfer_id},
            body=body, submitting=True,
        )
        data = response.get("data")
        batch_id = (data.get("batch_id") if isinstance(data, dict) else None) or response.get("batch_id")
        if not isinstance(batch_id, (str, int)) or isinstance(batch_id, bool) or not str(batch_id).strip():
            raise DesignKitError("美图未返回任务编号，提交结果待确认。", ambiguous=True)
        return str(batch_id)

    def poll(self, batch_id: str) -> DesignKitPoll:
        response = self._api("GET", "/v1/hackathon/query", params={"batch_id": batch_id})
        data = response.get("data")
        if not isinstance(data, dict):
            return DesignKitPoll()
        groups = data.get("items")
        images = []
        if isinstance(groups, dict):
            for group_key, group in groups.items():
                items = group.get("items", []) if isinstance(group, dict) else []
                if not isinstance(items, list):
                    continue
                for index, item in enumerate(items):
                    if not isinstance(item, dict):
                        continue
                    url = item.get("res_img")
                    url = url.strip() if isinstance(url, str) else ""
                    label = str(item.get("label") or f"商品图 {len(images) + 1}")[:80]
                    failed = str(item.get("status", "")).strip().lower() in _FAILED_STATUSES
                    item_id = item.get("item_id", item.get("id"))
                    legacy_slot = f"{group_key}:{index}"
                    slot = legacy_slot
                    if type(item_id) in (str, int) and str(item_id).strip():
                        slot = f"{group_key}:id:{str(item_id).strip()}"
                    images.append(DesignKitImage(slot, label, url or None, failed, legacy_slot if slot != legacy_slot else None))
        batch = groups.get(batch_id) if isinstance(groups, dict) and len(groups) == 1 else None
        scopes = (data, batch) if isinstance(batch, dict) else (data,)
        totals = [scope["total"] for scope in scopes if type(scope.get("total")) is int and scope["total"] > 0]
        statuses = [str(scope.get("status", "")).strip().lower() for scope in scopes]
        terminal = next((status for status in statuses if status in _TERMINAL_STATUSES), None)
        return DesignKitPoll(tuple(images[:100]), max(totals, default=None), terminal)

    def download(self, url: str) -> GeneratedImage:
        try:
            with self.http.stream("GET", _media_url(url), headers={"Accept": "image/*"}) as response:
                response.raise_for_status()
                buffer = io.BytesIO()
                for chunk in response.iter_bytes():
                    buffer.write(chunk)
                    if buffer.tell() > MAX_IMAGE_BYTES:
                        raise DesignKitError("美图成图超过本机下载大小限制。")
            buffer.seek(0)
            with Image.open(buffer) as image:
                media_type = _MIME_TYPES.get(image.format)
                image.verify()
            if not media_type:
                raise DesignKitError("美图成图格式暂不支持。")
            return GeneratedImage(buffer.getvalue(), media_type)
        except (httpx.HTTPError, UnidentifiedImageError, OSError, ValueError):
            raise DesignKitError("暂时无法保存这张美图成图，可以继续查询原任务。") from None
