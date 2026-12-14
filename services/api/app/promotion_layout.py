import io
import os
import re
from dataclasses import dataclass, fields, replace
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Tuple

from PIL import Image, ImageColor, ImageDraw, ImageFont, ImageOps

from .providers.base import ProviderError


_PRODUCT_PERCENT = re.compile(
    r"(?:瓶身和盒子|瓶盒|商品|产品|主体)[^。；，,\n%％]{0,26}?"
    r"(?:占|高度|画面)[^。；，,\n%％]{0,12}?(\d{1,3})\s*[%％]"
)
_FOOTER_PERCENT = re.compile(
    r"(?:底部(?:的)?(?:促销(?:信息)?区|信息区|区域)?|底栏|促销(?:信息)?区)"
    r"\s*(?:(?:约为|约占|占画面|高度|占比|压缩|缩小|缩窄|保持|留出|"
    r"缩至|缩到|调到|调为|变为|占|约|到|至|为|[：:])\s*)*(\d{1,3})\s*[%％]"
)
_COPY_LABELS = {
    "title": r"(?:主标题|(?<!活动)(?<!副)标题)",
    "price": r"(?:真实价格|活动价|到手价|价格)",
    "activity": r"(?:活动标题|活动信息|优惠规则)",
}
_NEGATIVE = re.compile(r"不要|不必|无需|禁止|不得|没有|没给|未提供|留空|暂不|参考图[里中的原先]")
_EDIT_PREFIX = re.compile(r"^继续修改图片\s+[\w-]+[：:]\s*")
_QUOTED = re.compile(r"[「『“\"][^」』”\"]+[」』”\"]")
_BACKGROUND_CUE = re.compile(r"背景|布景|光线|光影|侧光|场景|色调|配色")
_KEEP_BACKGROUND = re.compile(r"^(?:保持|保留|沿用|不要改动|不改动).{0,14}(?:背景|场景|光线|光影|色调|配色)")


@dataclass(frozen=True)
class PromotionLayout:
    product_percent: int = 60
    footer_percent: int = 22
    title: str = ""
    price: str = ""
    activity: str = ""
    border_color: str = "#E4261B"
    footer_color: str = "#C92117"
    accent_color: str = "#E8C58F"
    show_platform: bool = False


def parse_promotion_layout(value: Mapping[str, Any]) -> PromotionLayout:
    if not isinstance(value, Mapping) or set(value) != {item.name for item in fields(PromotionLayout)}:
        raise ValueError("促销版式字段有误")
    if type(value["product_percent"]) is not int or type(value["footer_percent"]) is not int:
        raise ValueError("商品和促销区占比应为整数百分比")
    if type(value["show_platform"]) is not bool:
        raise ValueError("展台设置无效")
    if not (20 <= value["product_percent"] <= 90 and 8 <= value["footer_percent"] <= 45
            and value["product_percent"] + value["footer_percent"] <= 94):
        raise ValueError("商品高度与促销区占比冲突，请缩小其中一项并留出间距。")
    for name in _COPY_LABELS:
        if not isinstance(value[name], str) or len(value[name]) > 60 or "\n" in value[name]:
            raise ValueError("促销文案应为不超过 60 字的单行文字")
    for name in ("border_color", "footer_color", "accent_color"):
        if not isinstance(value[name], str) or re.fullmatch(r"#[0-9A-Fa-f]{6}", value[name]) is None:
            raise ValueError("促销版式颜色无效")
    return PromotionLayout(**value)


def extract_promotion_layout(text: str, previous: Optional[PromotionLayout] = None) -> Optional[PromotionLayout]:
    clauses = [clause.strip() for clause in re.split(r"[。；，,\n]", text)]
    if previous is None and not any(
        re.search(r"促销|大促|活动主图|优惠主图|活动图", clause) and not _NEGATIVE.search(clause)
        for clause in clauses
    ):
        return None
    base = previous or PromotionLayout()
    changes: Dict[str, Any] = {}
    for key, pattern in (("product_percent", _PRODUCT_PERCENT), ("footer_percent", _FOOTER_PERCENT)):
        matches = [match for clause in clauses if not _NEGATIVE.search(clause)
                   and (match := pattern.search(_QUOTED.sub("", clause)))]
        if matches:
            changes[key] = int(matches[-1].group(1))
    if previous is not None and "product_percent" not in changes:
        if re.search(r"(?:放大|突出)(?:一下)?(?:商品|主体|瓶盒)|(?:商品|主体|瓶盒).{0,4}(?:放大|大一点)", text):
            changes["product_percent"] = min(base.product_percent + 6, 94 - base.footer_percent)
        elif re.search(r"缩小(?:商品|主体|瓶盒)|(?:商品|主体|瓶盒).{0,4}(?:缩小|小一点)", text):
            changes["product_percent"] = max(20, base.product_percent - 6)
    for key, label in _COPY_LABELS.items():
        for clause in re.split(r"[。；，\n]", text):
            if _NEGATIVE.search(clause) or re.search(r"参考图|如果|只有|等我", clause):
                if re.search(r"(?:清空|删掉|去掉|取消)\s*" + label, clause):
                    changes[key] = ""
                continue
            match = re.search(label + r"(?:文案)?\s*(?:暂用|改为|填写|用|写|为|是|[：:=])?\s*[「『“\"]([^」』”\"]{1,60})[」』”\"]", clause)
            if match:
                changes[key] = match.group(1).strip()
            elif re.search(r"(?:清空|删掉|去掉|取消)\s*" + label, clause):
                changes[key] = ""
            elif key == "price":
                price = re.search(label + r"\s*(?:改为|填写|用|为|是|[：:=])?\s*([¥￥]?\s*\d+(?:\.\d{1,2})?\s*元)", clause)
                if price:
                    changes[key] = price.group(1).strip()
            else:
                direct = re.search(label + r"(?:文案)?\s*(?:暂用|改为|为|写成|[：:=])\s*(.{1,60})$", clause)
                if direct:
                    changes[key] = direct.group(1).strip()
    for key, label in (("border_color", "边框"), ("footer_color", "红条|底栏"), ("accent_color", "香槟金|浅金")):
        color = re.search(r"(?:" + label + r")[^。；，\n#]{0,8}(#[\da-fA-F]{6})\b", text)
        if color:
            changes[key] = color.group(1)
    for clause in clauses:
        if "展台" in clause and not re.search(r"遮|挡|覆盖", clause):
            changes["show_platform"] = not bool(_NEGATIVE.search(clause))
    return parse_promotion_layout(vars(replace(base, **changes)))


def is_layout_only_update(text: str) -> bool:
    text = _EDIT_PREFIX.sub("", text)
    clauses = [item.strip() for item in re.split(r"[。；，,\n]", text) if item.strip()]
    clauses = [clause for clause in clauses if not _KEEP_BACKGROUND.search(clause)]
    return bool(clauses) and all(
        not re.search(r"背景|场景|光线|色调|配色|边框|材质|纹理|角度|字体|换色|换图", clause)
        and (
            _PRODUCT_PERCENT.search(clause) or _FOOTER_PERCENT.search(clause)
            or re.search(r"(?:放大|缩小|突出).{0,4}(?:商品|主体|瓶盒)|(?:商品|主体|瓶盒).{0,4}(?:放大|缩小|大一点|小一点)", clause)
            or re.search(r"主标题|活动信息|活动标题|价格|优惠规则", clause)
        )
        for clause in clauses
    )


def promotion_background_prompt(user_text: str, has_reference: bool, repair: str = "") -> str:
    user_text = _EDIT_PREFIX.sub("", user_text)
    direction = "。".join(
        clause.strip() for clause in re.split(r"[。；，\n]", user_text)
        if _BACKGROUND_CUE.search(clause) and not _KEEP_BACKGROUND.search(clause.strip())
        and not re.search(r"文案|价格|折扣|标题|文字|品牌", clause)
    )
    reference = (
        "参考图只借鉴背景的配色、布景造型和光线，排除原图商品、促销条和全部文字。"
        if has_reference else ""
    )
    return (
        "仅生成电商商品主图的空背景，中央留空摆放商品，底部留出排版空间。"
        + ("默认采用米白与香槟色立体布景、柔和侧光。" if not direction and not has_reference else "")
        +
        f"{reference}{direction[:500]}。{repair[:650]}。"
        "不要生成商品、包装、展台、人物、手、品牌、价格、活动、字母、汉字、边框或促销条。"
    )


def open_image(data: bytes) -> Image.Image:
    with Image.open(io.BytesIO(data)) as original:
        return ImageOps.exif_transpose(original).convert("RGBA")


def png_bytes(image: Image.Image) -> bytes:
    stream = io.BytesIO()
    image.save(stream, "PNG")
    return stream.getvalue()


def product_geometry(layout: PromotionLayout, product: Image.Image, size: Tuple[int, int]):
    width, height = size
    border = max(2, round(min(size) * 0.011))
    target_height = round(height * layout.product_percent / 100)
    product_width = round(product.width * target_height / product.height)
    if product_width < 1 or product_width > width - 6 * border:
        raise ProviderError("LAYOUT_SIZE_CONFLICT", "商品无法同时满足指定高度和画面宽度，请调整商品占比或画幅。")
    footer_height = round(height * layout.footer_percent / 100)
    footer_y = height - footer_height
    return ((width - product_width) // 2, (footer_y - target_height) // 2,
            product_width, target_height, footer_y, border)


def product_cutout(data: bytes) -> Image.Image:
    product = open_image(data)
    alpha = product.getchannel("A")
    if alpha.getextrema()[0] != 0:
        alpha = _automatic_mask(product)
        product.putalpha(alpha)
    bounds = alpha.getbbox()
    if bounds is None:
        raise ProviderError("PRODUCT_MASK_REQUIRED", "未识别到完整商品，请上传清晰的商品图或透明底 PNG。")
    return product.crop(bounds)


def _automatic_mask(product: Image.Image) -> Image.Image:
    import cv2
    import numpy as np

    sample = product.convert("RGB")
    sample.thumbnail((960, 960))
    rgb = np.ascontiguousarray(np.asarray(sample))
    width, height = sample.size
    mask = np.zeros((height, width), np.uint8)
    margins = max(1, width // 18), max(1, height // 16)
    left, top = margins
    try:
        cv2.grabCut(
            rgb, mask, (left, top, width - left * 2, height - top * 2),
            np.zeros((1, 65), np.float64), np.zeros((1, 65), np.float64),
            5, cv2.GC_INIT_WITH_RECT,
        )
    except cv2.error as error:
        raise ProviderError("PRODUCT_MASK_REQUIRED", "商品与背景难以分离，请上传清晰的正面图或透明底 PNG。") from error
    foreground = np.uint8(np.isin(mask, (cv2.GC_FGD, cv2.GC_PR_FGD)))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(foreground)
    greatest = max((row[cv2.CC_STAT_AREA] for row in stats[1:]), default=0)
    keep = [index for index in range(1, count) if stats[index, cv2.CC_STAT_AREA] >= greatest * 0.08]
    if not keep or greatest < width * height * 0.015 or sum(stats[i, cv2.CC_STAT_AREA] for i in keep) > width * height * 0.78:
        raise ProviderError("PRODUCT_MASK_REQUIRED", "抠图结果不可靠，请上传商品完整、背景干净的图片或透明底 PNG。")
    alpha = Image.fromarray(np.uint8(np.isin(labels, keep)) * 255)
    return alpha.resize(product.size, Image.Resampling.LANCZOS)


def _font(size: int):
    fonts = (
        Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/msyh.ttc",
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
        Path("/System/Library/Fonts/PingFang.ttc"),
    )
    for font in fonts:
        if font.is_file():
            return ImageFont.truetype(str(font), size=size)
    raise ProviderError("LAYOUT_FONT_REQUIRED", "缺少可排版中文的系统字体，请安装微软雅黑或 Noto Sans CJK。")


@dataclass(frozen=True)
class PromotionComposition:
    image: Image.Image
    background: Image.Image
    layers: Tuple[Dict[str, Any], ...]
    checks: Dict[str, float]


def compose_promotion(
    layout: PromotionLayout, product: Image.Image, background_bytes: bytes,
    size: Tuple[int, int], *, provider_ai_label: bool = False,
) -> PromotionComposition:
    width, height = size
    background = ImageOps.fit(open_image(background_bytes).convert("RGB"), size, Image.Resampling.LANCZOS)
    canvas = background.copy()
    draw = ImageDraw.Draw(canvas)
    layers = []

    def layer(key, name, kind, box, **extra):
        x, y, w, h = box
        layers.append(dict(id=key, name=name, type=kind, x=x, y=y, width=w, height=h,
                           opacity=100, visible=True, locked=key in ("scene", "ai-label"), **extra))

    def rectangle(key, name, box, color):
        x, y, w, h = box
        draw.rectangle((x, y, x + w - 1, y + h - 1), fill=ImageColor.getrgb(color))
        layer(key, name, "background", box, color=color)

    def write(key, name, content, box, color):
        if not content:
            return
        x, y, w, h = box
        font_size = max(12, min(h * 3 // 5, w // max(2, len(content))))
        font = _font(font_size)
        draw.text((x, y), content, font=font, fill=color, anchor="lt")
        layer(key, name, "text", box, content=content, color=color, fontSize=font_size)

    layer("scene", "生成背景", "image", (0, 0, width, height))
    product_x, product_y, product_width, target_height, footer_y, border = product_geometry(layout, product, size)
    footer_height = height - footer_y
    if layout.show_platform:
        platform_gap = footer_y - (product_y + target_height)
        platform_height = max(2, min(round(height * 0.045), platform_gap))
        platform_width = min(width - 4 * border, max(product_width + 6 * border, round(width * 0.59)))
        platform_x = (width - platform_width) // 2
        platform_y = product_y + target_height - platform_height // 3
        draw.ellipse((platform_x, platform_y, platform_x + platform_width - 1, platform_y + platform_height - 1),
                     fill="#F8F3E8")
        layer("platform", "象牙白展台", "background", (platform_x, platform_y, platform_width, platform_height),
              color="#F8F3E8", shape="ellipse")
    scaled = product.resize((product_width, target_height), Image.Resampling.LANCZOS)
    canvas.paste(scaled, (product_x, product_y), scaled.getchannel("A"))
    layer("product", "商品主体", "image", (product_x, product_y, product_width, target_height))
    rectangle("footer", "底部促销区", (0, footer_y, width, footer_height), layout.footer_color)
    divider = round(width * 0.32)
    strip_height = round(footer_height * 0.37)
    rectangle("activity-strip", "活动信息栏", (divider, footer_y, width - divider, strip_height), layout.accent_color)
    rectangle("price-area", "独立价格位", (0, footer_y, divider - border, footer_height), layout.accent_color)
    inset = border * 3
    write("price", "价格", layout.price, (inset, footer_y + footer_height // 4, divider - inset * 2, footer_height // 2), "#8F1E14")
    write("activity", "活动文案", layout.activity, (divider + inset, footer_y + strip_height // 5, width - divider - inset * 2, strip_height), "#351F1A")
    write("title", "主标题", layout.title, (divider + inset, footer_y + strip_height + inset, width - divider - inset * 2, footer_height - strip_height - inset), "#FFFFFF")
    for key, box in (
        ("top", (0, 0, width, border)), ("left", (0, border, border, height - 2 * border)),
        ("right", (width - border, border, border, height - 2 * border)), ("bottom", (0, height - border, width, border)),
    ):
        rectangle("border-" + key, "促销边框", box, layout.border_color)
    if provider_ai_label:
        label_width = max(120, round(width * 0.095))
        label_height = max(24, width // 38)
        write("ai-label", "AI 生成标识", "AI生成",
              (width - label_width - border, height - label_height - border, label_width, label_height), "#FFFFFF")
    checks = {
        "product_percent": round(target_height * 100 / height, 2),
        "footer_percent": round(footer_height * 100 / height, 2),
        "product_footer_gap_px": footer_y - (product_y + target_height),
    }
    return PromotionComposition(canvas, background, tuple(reversed(layers)), checks)
