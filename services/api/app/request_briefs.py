import re
from dataclasses import asdict, dataclass
from typing import Any, Dict, Mapping, Optional, Tuple, Union

from .promotion_layout import PromotionLayout, parse_promotion_layout

REQUIREMENT_CATEGORIES = (
    "TEXTURE_DETAIL",
    "SCENE_COLOR",
    "COMPOSITION_LAYOUT",
    "DETAIL_CLEANUP",
    "OTHER",
)
ASPECT_RATIOS = ("1:1", "3:4", "4:3", "16:9", "9:16")
MAX_BRIEF_REQUIREMENTS = 12
FIXED_PRESERVE_RULE = "保持商品版型、颜色、材质、图案、文字和配件与原商品图一致"
FIXED_FORBIDDEN_CHANGE = "不得添加水印、人物肢体、虚构文字或改变商品部件数量"
STYLE_REFERENCE_REQUIREMENT = "style-reference"
_ASPECT_RATIO_IN_TEXT = re.compile(r"(?<![\d:：])(?:1\s*[:：]\s*1|3\s*[:：]\s*4|4\s*[:：]\s*3|16\s*[:：]\s*9|9\s*[:：]\s*16)(?![\d:：])")


def requested_aspect_ratio(text: str) -> Optional[str]:
    ratios = {re.sub(r"\s+", "", match).replace("：", ":") for match in _ASPECT_RATIO_IN_TEXT.findall(text)}
    return next(iter(ratios)) if len(ratios) == 1 else None


class BriefValidationError(ValueError):
    pass


@dataclass(frozen=True)
class Requirement:
    id: str
    category: str
    label: str
    instruction: str
    acceptance_criteria: str


@dataclass(frozen=True)
class RequestBrief:
    required_changes: Tuple[Requirement, ...]
    preserve_rules: Tuple[str, ...]
    forbidden_changes: Tuple[str, ...]
    aspect_ratio: str
    style_reference_asset_id: Optional[str] = None
    promotion_layout: Optional[PromotionLayout] = None

    def to_dict(self) -> Dict[str, Any]:
        value = {
            "required_changes": [asdict(item) for item in self.required_changes],
            "preserve_rules": list(self.preserve_rules),
            "forbidden_changes": list(self.forbidden_changes),
            "aspect_ratio": self.aspect_ratio,
        }
        if self.style_reference_asset_id is not None:
            value["style_reference_asset_id"] = self.style_reference_asset_id
        if self.promotion_layout is not None:
            value["promotion_layout"] = asdict(self.promotion_layout)
        return value


def request_brief_from_mapping(
    value: Union[RequestBrief, Mapping[str, Any]]
) -> RequestBrief:
    if isinstance(value, RequestBrief):
        return value
    required = {"required_changes", "preserve_rules", "forbidden_changes", "aspect_ratio"}
    if not isinstance(value, Mapping) or set(value) - {"style_reference_asset_id", "promotion_layout"} != required:
        raise BriefValidationError("请求合同字段无效")
    style_reference = value.get("style_reference_asset_id")
    requirements = _requirements(value["required_changes"], persisted=True, maximum=MAX_BRIEF_REQUIREMENTS)
    if bool(style_reference) != any(item.id == STYLE_REFERENCE_REQUIREMENT for item in requirements):
        raise BriefValidationError("风格参考图和验收项不匹配")
    return RequestBrief(
        required_changes=requirements,
        preserve_rules=_rules(value, "preserve_rules", FIXED_PRESERVE_RULE),
        forbidden_changes=_rules(value, "forbidden_changes", FIXED_FORBIDDEN_CHANGE),
        aspect_ratio=_aspect_ratio(value, "1:1"),
        style_reference_asset_id=_text(style_reference, "style_reference_asset_id", 100) if style_reference is not None else None,
        promotion_layout=parse_promotion_layout(value["promotion_layout"]) if "promotion_layout" in value else None,
    )


def _text(value: Any, field: str, maximum: int) -> str:
    if not isinstance(value, str):
        raise BriefValidationError(f"{field} 必须是文本")
    normalized = re.sub(r"\s+", " ", value).strip()
    if not 1 <= len(normalized) <= maximum:
        raise BriefValidationError(f"{field} 长度无效")
    return normalized


def _rules(arguments: Mapping[str, Any], key: str, fixed: str) -> Tuple[str, ...]:
    raw = arguments.get(key, ())
    if raw is None:
        raw = ()
    if not isinstance(raw, (list, tuple)) or len(raw) > 16:
        raise BriefValidationError(f"{key} 必须是最多 16 项的列表")
    result = []
    for value in raw:
        normalized = _text(value, key, 500)
        if normalized not in result:
            result.append(normalized)
    if fixed not in result:
        result.append(fixed)
    return tuple(result)


def _aspect_ratio(arguments: Mapping[str, Any], default: str) -> str:
    value = arguments.get("aspect_ratio", default)
    if value not in ASPECT_RATIOS:
        raise BriefValidationError("画面比例无效")
    return value


def _requirements(raw: Any, *, persisted: bool = False, maximum: int = 8) -> Tuple[Requirement, ...]:
    if not isinstance(raw, (list, tuple)) or not 1 <= len(raw) <= maximum:
        raise BriefValidationError(f"requirements 必须包含 1 至 {maximum} 项")
    required_keys = {"category", "label", "instruction", "acceptance_criteria"}
    if persisted:
        required_keys.add("id")
    result = []
    fingerprints = set()
    ids = set()
    for index, item in enumerate(raw, 1):
        if not isinstance(item, Mapping) or set(item) != required_keys:
            raise BriefValidationError("修改项字段不完整或包含额外字段")
        category = item.get("category")
        if category not in REQUIREMENT_CATEGORIES:
            raise BriefValidationError("修改项类别无效")
        requirement_id = _text(item.get("id"), "id", 100) if persisted else f"req-{index}"
        if requirement_id in ids:
            raise BriefValidationError("修改项 ID 重复")
        ids.add(requirement_id)
        requirement = Requirement(
            id=requirement_id,
            category=category,
            label=_text(item.get("label"), "label", 100),
            instruction=_text(item.get("instruction"), "instruction", 2000),
            acceptance_criteria=_text(
                item.get("acceptance_criteria"), "acceptance_criteria", 1000
            ),
        )
        fingerprint = (
            requirement.category,
            requirement.label,
            requirement.instruction,
            requirement.acceptance_criteria,
        )
        if fingerprint in fingerprints:
            raise BriefValidationError("修改项重复")
        fingerprints.add(fingerprint)
        result.append(requirement)
    return tuple(result)


def normalize_direct_brief(
    arguments: Mapping[str, Any], *, default_aspect_ratio: str
) -> RequestBrief:
    direct_sources = [key for key in ("requirements", "prompt", "instruction") if key in arguments]
    if len(direct_sources) != 1:
        raise BriefValidationError("必须且只能提供一种修改要求")
    source = direct_sources[0]
    if source == "requirements":
        requirements = _requirements(arguments["requirements"])
    else:
        instruction = _text(arguments[source], source, 2000)
        requirements = (
            Requirement(
                id="req-1",
                category="OTHER",
                label="用户直接要求",
                instruction=instruction,
                acceptance_criteria=f"生成结果应完整执行该项要求：{instruction[:970]}",
            ),
        )
    return RequestBrief(
        required_changes=requirements,
        preserve_rules=_rules(arguments, "preserve_rules", FIXED_PRESERVE_RULE),
        forbidden_changes=_rules(arguments, "forbidden_changes", FIXED_FORBIDDEN_CHANGE),
        aspect_ratio=_aspect_ratio(arguments, default_aspect_ratio),
    )


def resolve_requirement_selection(
    requirement_set: Mapping[str, Any],
    arguments: Mapping[str, Any],
    *,
    session_id: str,
    source_generation_id: str,
    default_aspect_ratio: str,
) -> RequestBrief:
    if requirement_set.get("session_id") != session_id:
        raise BriefValidationError("建议集不属于当前会话")
    if requirement_set.get("source_generation_id") != source_generation_id:
        raise BriefValidationError("建议集与当前源图不匹配")
    persisted = _requirements(requirement_set.get("requirements"), persisted=True)
    select_all = arguments.get("select_all") is True
    selected_raw = arguments.get("selected_requirement_ids")
    if select_all == (selected_raw is not None):
        raise BriefValidationError("必须且只能使用全选或部分选择")
    if select_all:
        selected = persisted
    else:
        if not isinstance(selected_raw, (list, tuple)) or not selected_raw:
            raise BriefValidationError("已选修改项不能为空")
        selected_ids = []
        for item in selected_raw:
            requirement_id = _text(item, "selected_requirement_ids", 100)
            if requirement_id in selected_ids:
                raise BriefValidationError("已选修改项 ID 重复")
            selected_ids.append(requirement_id)
        known_ids = {item.id for item in persisted}
        if any(item not in known_ids for item in selected_ids):
            raise BriefValidationError("已选修改项包含未知 ID")
        selected_set = set(selected_ids)
        selected = tuple(item for item in persisted if item.id in selected_set)
    return RequestBrief(
        required_changes=tuple(selected),
        preserve_rules=_rules(arguments, "preserve_rules", FIXED_PRESERVE_RULE),
        forbidden_changes=_rules(arguments, "forbidden_changes", FIXED_FORBIDDEN_CHANGE),
        aspect_ratio=_aspect_ratio(arguments, default_aspect_ratio),
    )


def compile_request_text(brief: RequestBrief) -> str:
    lines = ["必须逐项执行以下修改："]
    for item in brief.required_changes:
        lines.append(
            f"{item.id} [{item.category}] {item.label}：{item.instruction}；"
            f"验收标准：{item.acceptance_criteria}"
        )
    lines.append("必须保持：" + "；".join(brief.preserve_rules))
    lines.append("禁止改变：" + "；".join(brief.forbidden_changes))
    return "\n".join(lines)
