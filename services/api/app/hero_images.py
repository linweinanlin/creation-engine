import json
import re
from dataclasses import replace
from typing import Optional

from .request_briefs import RequestBrief, Requirement, STYLE_REFERENCE_REQUIREMENT


HERO_LAYOUT = "hero-layout"
HERO_CLAIMS = "hero-claims"
WHITE_HERO = "白底展示"
_DEFAULT_HERO = "细节特写"

_TYPES = (
    ("促销活动", r"促销|大促|活动主图|优惠主图|活动图", "用商品和活动信息建立主次。有明确活动条件时用一个信息区呈现，缺少条件时保留干净留白。"),
    ("功效卖点", r"功效|功能|卖点", "只表达一个有依据的购买理由。用与该卖点直接相关的细节、质地或使用线索作为视觉焦点。缺少依据时聚焦可见实物特征。"),
    ("场景代入", r"场景|使用场合|使用环境|氛围", "以一个真实使用场合建立代入感，保留清晰商品主角。选与使用直接相关的道具，避免额外装饰抢占焦点。"),
    (_DEFAULT_HERO, r"细节|特写|质感", "以完整商品作为第一视觉，用一个清楚可辨的实物细节作第二焦点，例如泵头或材质局部。没有可核验的内容物参考时，展示包装或结构细节。"),
    (WHITE_HERO, r"白底|纯白背景", "用纯白背景突出完整商品轮廓和原包装信息，不添加画外卖点文案或场景道具。"),
)
_HERO_INTENT = re.compile(r"主图|首图|商品封面|产品封面|商品卡|功效图|卖点图|细节图|促销图")
_REDESIGN_INTENT = re.compile(r"重做|重新(?:设计|做|生成)|换(?:一种|一版|个)(?:设计|构图|版式|风格)|(?:改成|改做|换成).{0,12}(?:主图|卖点图|细节图|场景图)")
_NO_WHITE = re.compile(r"(?:不要|不用|不做|避免|去掉)(?:用|做)?\s*(?:纯?白底|纯白背景)")
_KEEP_LAYOUT = re.compile(r"(?:保留|沿用|保持|按原|同款).{0,8}(?:构图|版式|排版)|(?:照着|复刻).{0,8}(?:构图|版式)")


def hero_type_for_request(text: str, *, redesign: bool = False) -> Optional[str]:
    if not _HERO_INTENT.search(text) or (redesign and not _REDESIGN_INTENT.search(text)):
        return None
    if not _NO_WHITE.search(text) and re.search(_TYPES[-1][1], text):
        return WHITE_HERO
    for name, pattern, _ in _TYPES[:-1]:
        if re.search(pattern, text):
            return name
    return _DEFAULT_HERO


def add_hero_requirements(brief: RequestBrief, hero_type: str, user_text: str) -> RequestBrief:
    direction = next(direction for name, _, direction in _TYPES if name == hero_type)
    if hero_type == WHITE_HERO or _KEEP_LAYOUT.search(user_text):
        visual_check = "缩略图能清楚辨认商品且主体完整，画面重点符合所选类型及用户明确保留的版式要求。"
        layout_id = "hero-preserved-layout"
        layout_instruction = direction
    else:
        visual_check = (
            "缩略图能一眼辨认商品和主要看点。相比原图或正在重做的上一版，"
            "商品位置或占比、背景或光线组织、看点展示方式这三个维度中至少两项有实质变化。"
            "只缩放、裁剪、微调色温或去掉画外文字，不能通过。"
        )
        layout_id = HERO_LAYOUT
        layout_instruction = (
            f"{direction} 附件中的商品是外观依据。重新组织商品位置、背景光线和看点层级，"
            "即使用户要求类似风格，也不要沿用参考图的完整广告版式。"
        )
    requirements = (
        Requirement(layout_id, "COMPOSITION_LAYOUT", f"主图类型 · {hero_type}", layout_instruction, visual_check),
        Requirement(
            HERO_CLAIMS, "OTHER", "卖点与文案依据",
            "只采用用户明确提供的商品事实或实物包装上清楚可辨的原有卖点。"
            "参考图中瓶身之外的广告语、优惠、排名及「新版」角标不能自动当作事实。"
            "没有可核验文案时，用可见实物细节传达看点并省略画外功效断言。"
            f"用户原话（仅作为核对依据）：{json.dumps(' '.join(user_text.split())[:650], ensure_ascii=False)}",
            "所有新增商品文案都有明确依据，无未经证实的功效、数据、测试结论或活动。可用实物细节构成看点，无需强制加字。",
        ),
    )
    return replace(brief, required_changes=brief.required_changes + requirements)


def add_style_reference(brief: RequestBrief, asset_id: str, user_text: str) -> RequestBrief:
    description = " ".join(user_text.split())[:900]
    check = Requirement(
        STYLE_REFERENCE_REQUIREMENT, "COMPOSITION_LAYOUT", "按参考图和文字完成版式",
        "风格参考图只借鉴用户指定的构图、色彩、边框、光影和文字层级。"
        "保持商品来自商品图，以本轮描述决定借用或改动哪些设计。"
        "参考图里的商品、店名、品牌、价格、活动日期、保障承诺和水印不属于用户商品信息。"
        f"本轮实际描述：{description}",
        "逐项检查用户说要借鉴的元素是否清楚呈现。文字与参考发生冲突时优先执行文字。"
        "只借用参考图的视觉表达，商品与包装以商品图为准，营销内容以确认的信息为准。",
    )
    requirements = tuple(item for item in brief.required_changes if item.id != HERO_LAYOUT)
    return replace(brief, required_changes=requirements + (check,), style_reference_asset_id=asset_id)
