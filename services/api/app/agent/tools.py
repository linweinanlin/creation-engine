from typing import Any, Dict, Mapping, Set

from ..quality import ALLOWED_DEFECT_CODES
from ..request_briefs import REQUIREMENT_CATEGORIES


ASPECT_RATIOS = {"1:1", "3:4", "4:3", "16:9", "9:16"}
PAID_TOOLS = {
    "generate_product_image",
    "edit_previous_image",
    "create_white_background",
    "retry_generation",
}
FREE_TOOLS = {
    "list_generation_history",
    "report_generation_defect",
    "propose_edit_requirements",
}


class ToolPolicyError(ValueError):
    pass


def _object_schema(properties: Dict[str, Any], required=()):
    return {
        "type": "object",
        "properties": properties,
        "required": list(required),
        "additionalProperties": False,
    }


REQUIREMENT_SCHEMA = _object_schema(
    {
        "category": {"type": "string", "enum": list(REQUIREMENT_CATEGORIES)},
        "label": {"type": "string", "minLength": 1, "maxLength": 100},
        "instruction": {"type": "string", "minLength": 1, "maxLength": 2000},
        "acceptance_criteria": {"type": "string", "minLength": 1, "maxLength": 1000},
    },
    ("category", "label", "instruction", "acceptance_criteria"),
)
REQUIREMENTS_SCHEMA = {
    "type": "array",
    "minItems": 1,
    "maxItems": 8,
    "items": REQUIREMENT_SCHEMA,
}
RULES_SCHEMA = {
    "type": "array",
    "maxItems": 16,
    "items": {"type": "string", "minLength": 1, "maxLength": 500},
}


TOOL_SCHEMAS = (
    {
        "type": "function",
        "function": {
            "name": "propose_edit_requirements",
            "description": "为当前会话中已有候选图的任务保存可选修改建议，不生成图片。",
            "parameters": _object_schema(
                {
                    "source_generation_id": {"type": "string"},
                    "requirements": REQUIREMENTS_SCHEMA,
                },
                ("source_generation_id", "requirements"),
            ),
        },
    },
    {
        "type": "function",
        "function": {
            "name": "report_generation_defect",
            "description": "记录用户对当前会话某张生成图明确指出的质量缺陷，不生成图片。",
            "parameters": _object_schema(
                {
                    "generation_id": {"type": "string"},
                    "defect_code": {
                        "type": "string",
                        "enum": list(ALLOWED_DEFECT_CODES),
                    },
                    "description": {"type": "string", "minLength": 1, "maxLength": 500},
                },
                ("generation_id", "defect_code", "description"),
            ),
        },
    },
    {
        "type": "function",
        "function": {
            "name": "generate_product_image",
            "description": "根据当前会话中用户上传的商品图生成一张场景商品图。",
            "parameters": _object_schema(
                {
                    "input_asset_id": {"type": "string"},
                    "prompt": {"type": "string", "minLength": 1, "maxLength": 2000},
                    "requirements": REQUIREMENTS_SCHEMA,
                    "preserve_rules": RULES_SCHEMA,
                    "forbidden_changes": RULES_SCHEMA,
                    "aspect_ratio": {"type": "string", "enum": sorted(ASPECT_RATIOS)},
                },
                ("input_asset_id", "aspect_ratio"),
            ),
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_previous_image",
            "description": "基于当前会话中已有候选图的任务继续修改，支持质检失败的结果。",
            "parameters": _object_schema(
                {
                    "source_generation_id": {"type": "string"},
                    "instruction": {"type": "string", "minLength": 1, "maxLength": 2000},
                    "requirements": REQUIREMENTS_SCHEMA,
                    "requirement_set_id": {"type": "string"},
                    "select_all": {"type": "boolean"},
                    "selected_requirement_ids": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 8,
                        "items": {"type": "string", "minLength": 1, "maxLength": 100},
                    },
                    "preserve_rules": RULES_SCHEMA,
                    "forbidden_changes": RULES_SCHEMA,
                    "aspect_ratio": {"type": "string", "enum": sorted(ASPECT_RATIOS)},
                },
                ("source_generation_id",),
            ),
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_white_background",
            "description": "为当前会话商品图制作受业务约束的白底电商主图。",
            "parameters": _object_schema(
                {
                    "input_asset_id": {"type": "string"},
                    "instruction": {"type": ["string", "null"], "maxLength": 2000},
                },
                ("input_asset_id", "instruction"),
            ),
        },
    },
    {
        "type": "function",
        "function": {
            "name": "retry_generation",
            "description": "仅在用户明确要求时重试当前会话中的失败任务。",
            "parameters": _object_schema(
                {"generation_id": {"type": "string"}}, ("generation_id",)
            ),
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_generation_history",
            "description": "查询当前会话真实的历史生图任务。",
            "parameters": _object_schema(
                {"limit": {"type": "integer", "minimum": 1, "maximum": 20}}, ("limit",)
            ),
        },
    },
)


def validate_tool_arguments(name: str, raw: Mapping[str, Any]) -> Dict[str, Any]:
    if name not in PAID_TOOLS | FREE_TOOLS:
        raise ToolPolicyError("未知工具")
    if not isinstance(raw, Mapping):
        raise ToolPolicyError("工具参数必须是对象")
    arguments = dict(raw)
    allowed: Dict[str, Set[str]] = {
        "generate_product_image": {
            "input_asset_id", "prompt", "requirements", "preserve_rules",
            "forbidden_changes", "aspect_ratio",
        },
        "edit_previous_image": {
            "source_generation_id", "instruction", "requirements", "requirement_set_id",
            "select_all", "selected_requirement_ids", "preserve_rules",
            "forbidden_changes", "aspect_ratio",
        },
        "create_white_background": {"input_asset_id", "instruction"},
        "retry_generation": {"generation_id"},
        "list_generation_history": {"limit"},
        "report_generation_defect": {"generation_id", "defect_code", "description"},
        "propose_edit_requirements": {"source_generation_id", "requirements"},
    }
    if set(arguments) - allowed[name]:
        raise ToolPolicyError("工具参数包含未授权字段")

    required = {
        "generate_product_image": {"input_asset_id", "aspect_ratio"},
        "edit_previous_image": {"source_generation_id"},
        "create_white_background": {"input_asset_id", "instruction"},
        "retry_generation": {"generation_id"},
        "list_generation_history": {"limit"},
        "report_generation_defect": {"generation_id", "defect_code", "description"},
        "propose_edit_requirements": {"source_generation_id", "requirements"},
    }[name]
    if not required.issubset(arguments):
        raise ToolPolicyError("工具参数不完整")

    if name == "generate_product_image":
        if "requirements" in arguments and "prompt" in arguments:
            arguments.pop("prompt")
        if ("requirements" in arguments) == ("prompt" in arguments):
            raise ToolPolicyError("生图必须且只能提供一种修改要求")
    if name == "edit_previous_image":
        direct_count = sum(key in arguments for key in ("requirements", "instruction"))
        set_count = int("requirement_set_id" in arguments)
        if direct_count + set_count != 1:
            raise ToolPolicyError("修改必须且只能提供直接要求或建议集")
        if set_count:
            if "select_all" in arguments and arguments["select_all"] is not True:
                raise ToolPolicyError("select_all 只能为 true")
            has_all = arguments.get("select_all") is True
            has_selected = "selected_requirement_ids" in arguments
            if has_all == has_selected:
                raise ToolPolicyError("建议集必须且只能全选或部分选择")
        elif any(key in arguments for key in (
            "select_all", "selected_requirement_ids"
        )):
            raise ToolPolicyError("只有建议集可以使用选择参数")

    for key in ("input_asset_id", "source_generation_id", "generation_id", "requirement_set_id"):
        if key in arguments and (not isinstance(arguments[key], str) or not arguments[key].strip()):
            raise ToolPolicyError(f"{key} 无效")
    for key in ("prompt", "instruction"):
        if key in arguments and arguments[key] is not None:
            if not isinstance(arguments[key], str) or not 1 <= len(arguments[key].strip()) <= 2000:
                raise ToolPolicyError(f"{key} 无效")
            arguments[key] = arguments[key].strip()
    if "aspect_ratio" in arguments and arguments["aspect_ratio"] not in ASPECT_RATIOS:
        raise ToolPolicyError("画面比例无效")
    if "requirements" in arguments:
        requirements = arguments["requirements"]
        if not isinstance(requirements, list) or not 1 <= len(requirements) <= 8:
            raise ToolPolicyError("修改项数量无效")
        expected = {"category", "label", "instruction", "acceptance_criteria"}
        for item in requirements:
            if not isinstance(item, Mapping) or set(item) != expected:
                raise ToolPolicyError("修改项字段无效")
            if item.get("category") not in REQUIREMENT_CATEGORIES:
                raise ToolPolicyError("修改项类别无效")
            for key, maximum in (("label", 100), ("instruction", 2000),
                                 ("acceptance_criteria", 1000)):
                value = item.get(key)
                if not isinstance(value, str) or not 1 <= len(value.strip()) <= maximum:
                    raise ToolPolicyError(f"{key} 无效")
    for key in ("preserve_rules", "forbidden_changes"):
        if key in arguments:
            rules = arguments[key]
            if not isinstance(rules, list) or len(rules) > 16:
                raise ToolPolicyError(f"{key} 无效")
            if any(not isinstance(item, str) or not 1 <= len(item.strip()) <= 500 for item in rules):
                raise ToolPolicyError(f"{key} 无效")
    if "selected_requirement_ids" in arguments:
        selected = arguments["selected_requirement_ids"]
        if not isinstance(selected, list) or not 1 <= len(selected) <= 8:
            raise ToolPolicyError("已选修改项无效")
        if any(not isinstance(item, str) or not item.strip() for item in selected):
            raise ToolPolicyError("已选修改项无效")
    if name == "report_generation_defect":
        if arguments["defect_code"] not in ALLOWED_DEFECT_CODES:
            raise ToolPolicyError("缺陷代码无效")
        description = arguments["description"]
        if not isinstance(description, str) or not 1 <= len(description.strip()) <= 500:
            raise ToolPolicyError("缺陷描述无效")
        arguments["description"] = description.strip()
    if name == "list_generation_history":
        limit = arguments["limit"]
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 20:
            raise ToolPolicyError("历史数量无效")
    return arguments
