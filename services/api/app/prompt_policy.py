from typing import Any, Mapping, Union

from .hero_images import HERO_LAYOUT
from .quality import QualityReport
from .request_briefs import (
    STYLE_REFERENCE_REQUIREMENT,
    RequestBrief,
    compile_request_text,
    normalize_direct_brief,
    request_brief_from_mapping,
)
from .repositories import AgentRepository


DEFECT_GUIDANCE: Mapping[str, str] = {
    "PRODUCT_STRUCTURE": "商品结构、比例、轮廓、部件数量和关键细节必须与源图一致，不得变形、缺失或凭空增加。",
    "HAND_ANATOMY": "若画面出现手部，必须五指数量正确、清晰分离、关节比例自然，不得粘连、缺失或重复。",
    "HUMAN_ANATOMY": "若画面出现人物，肢体数量、连接关系和姿态必须自然，不得扭曲、穿模或出现多余肢体。",
    "TEXT_LOGO": "品牌、商标和包装文字必须保持源图内容与结构，不得错字、乱码、替换或虚构。",
    "COLOR_MATERIAL": "商品颜色、纹理、透明度、光泽和材质必须与源图一致，不得发生无授权偏色或材质替换。",
    "COMPOSITION": "商品主体必须完整清晰、无遮挡、不过度裁切，画面重心和留白适合电商发布。",
    "ARTIFACT": "成品不得出现重影、断裂、融化、重复结构、异常边缘、脏点或其他明显生成瑕疵。",
    "WATERMARK": "除源商品自带的品牌信息外，不得生成额外水印、平台标识、签名或无关文字。",
}

REQUIREMENT_GUIDANCE: Mapping[str, str] = {
    "TEXTURE_DETAIL": "纹理细节类要求必须逐项对照验收标准，增强清晰度时不得改变原有纹样、材质或结构。",
    "SCENE_COLOR": "场景色调类要求只能改变环境氛围，必须锁定商品本身的颜色、白平衡和材质。",
    "COMPOSITION_LAYOUT": "构图排版类要求必须明确主体位置、完整度和留白，不得改变商品部件关系。",
    "DETAIL_CLEANUP": "细节清理类要求必须只移除指定干扰物或瑕疵，修补区域需与周边光影和纹理连续。",
    "OTHER": "其他修改要求必须保留明确的指令与可视验收标准，不得以整体重设计代替。",
}

_BASE_RULES = (
    "保持商品结构、比例、轮廓和关键细节与源图一致。",
    "不得改写品牌文字、商标或包装信息。",
    "不得改变商品颜色与材质，除非用户明确要求且不影响商品真实性。",
)


class ImagePromptPolicy:
    def __init__(self, repository: AgentRepository):
        self.repository = repository

    def build_initial(
        self,
        brief: Union[RequestBrief, Mapping[str, Any], str],
        *,
        has_previous: bool = False,
    ) -> str:
        canonical = self._brief(brief)
        roles = "第一张参考图是不可变的原始商品真实性基准。"
        if has_previous:
            roles += "第二张参考图是上一版成品，只延续其场景、构图和未要求改变的区域。"
        if canonical.style_reference_asset_id:
            roles += f"第{3 if has_previous else 2}张图是风格参考，只借鉴用户指定的设计，商品及其包装来自第一张图。"
        return f"{roles}\n{self._compile(canonical)}"

    def verified_promotion_guidance(self) -> str:
        guidance = {
            "TEXT_LOGO": "参考图的招牌、价格、标签一律当成空白区域，只生成无字的布景。",
            "WATERMARK": "背景中不要出现参考图自带的署名、平台标志或广告角标。",
            "ARTIFACT": "背景只保留连续的墙面与柔和光影，避免重复纹样和悬空装饰。",
            "HAND_ANATOMY": "保持为无人空场景，不出现手、手臂或人体剪影。",
            "HUMAN_ANATOMY": "保持为无人空场景，不出现手、手臂或人体剪影。",
        }
        enabled = {row["defect_code"] for row in self.repository.list_quality_defect_memories(enabled_only=True)}
        confirmed = set()
        for repair in self.repository.verified_promotion_repairs():
            before = {item["code"] for item in repair["before"]}
            after = {item["code"] for item in repair["after"]}
            confirmed.update(before - after)
        return "；".join(dict.fromkeys(
            instruction for code, instruction in guidance.items() if code in (enabled & confirmed)
        ))

    def build_repair(
        self,
        brief: Union[RequestBrief, Mapping[str, Any], str],
        report: QualityReport,
        *,
        has_previous: bool = False,
    ) -> str:
        canonical = self._brief(brief)
        requirements = {item.id: item for item in canonical.required_changes}
        failed_requirements = [
            check for check in report.requirement_checks if check.status != "PASS"
        ]
        passed_requirement_ids = [
            check.requirement_id for check in report.requirement_checks
            if check.status == "PASS"
        ]
        repairs = []
        for check in failed_requirements:
            requirement = requirements.get(check.requirement_id)
            if requirement is None:
                continue
            if check.status == "PARTIAL":
                repairs.append(
                    f"- [{requirement.id}] {requirement.label}，质检证据：{check.evidence}；"
                    "冻结该要求中已通过的部分，只修未完成部分。"
                    f"以原要求「{requirement.instruction}」和验收标准「{requirement.acceptance_criteria}」为准。"
                )
                continue
            repairs.append(
                f"- [{requirement.id}] {requirement.label}：{requirement.instruction}；"
                f"验收标准：{requirement.acceptance_criteria}；"
                f"首次质检：{check.status}，{check.evidence}"
            )
        for check in report.preservation_checks:
            if check.status != "PASS":
                repairs.append(
                    f"- [商品保持 {check.code}] {check.evidence}；"
                    "只恢复与原商品一致，不重新设计。"
                )
        for defect in report.defects:
            repairs.append(
                f"- [{defect.code}] 区域：{defect.region}；证据：{defect.evidence}；"
                f"局部修复：{defect.repair_instruction}"
            )
        repair_section = "\n".join(repairs) or "- 未提供可执行缺陷，不得进行其他改动。"
        roles = "第一张参考图是不可变的原始商品真实性基准。"
        if has_previous:
            roles += "第2张是上一版成品。"
        next_image = 3 if has_previous else 2
        if canonical.style_reference_asset_id:
            roles += f"第{next_image}张是风格参考，继续按用户描述借鉴。"
            next_image += 1
        roles += f"第{next_image}张是首次失败候选图。"
        freeze = ", ".join(passed_requirement_ids) if passed_requirement_ids else "无"
        layout_failed = any(
            check.status == "FAIL" and check.requirement_id in (HERO_LAYOUT, STYLE_REFERENCE_REQUIREMENT)
            for check in failed_requirements
        )
        scope = (
            "本次需要重做主图版式。失败候选图仅供诊断。调整商品在画布中的摆位、背景光线和卖点区，保持实物完整。"
            if layout_failed else "本次是局部质量修复，只处理以下已确认问题。"
        )
        limits = (
            "保留商品结构、品牌、颜色、材质和用户明确指定的要素。与失败版式相关的旧布局和光影允许重新设计。"
            if layout_failed else "不得改变未被指出的商品区域、品牌文字、颜色、材质、构图意图或背景主体关系。"
        )
        return (
            f"{roles}\n"
            f"{scope}\n"
            f"{repair_section}\n"
            f"冻结已通过要求：{freeze}。\n"
            f"必须保持：{'；'.join(canonical.preserve_rules)}\n"
            f"禁止改变：{'；'.join(canonical.forbidden_changes)}\n"
            f"{self._quality_rules()}\n"
            f"{limits}"
        )

    @staticmethod
    def _brief(value: Union[RequestBrief, Mapping[str, Any], str]) -> RequestBrief:
        if isinstance(value, str):
            return normalize_direct_brief(
                {"prompt": value, "aspect_ratio": "1:1"},
                default_aspect_ratio="1:1",
            )
        return request_brief_from_mapping(value)

    def _compile(self, brief: RequestBrief) -> str:
        prompt = compile_request_text(brief)
        return f"{prompt}\n\n{self._quality_rules()}"

    def _quality_rules(self) -> str:
        memories = self.repository.list_quality_defect_memories(enabled_only=True)[:20]
        requirement_memories = self.repository.list_requirement_failure_memories(
            enabled_only=True
        )[:20]
        learned = [memory["guidance"] for memory in memories]
        learned.extend(memory["guidance"] for memory in requirement_memories)
        rules = list(_BASE_RULES)
        for guidance in learned:
            if guidance not in rules:
                rules.append(guidance)
        rule_text = "\n".join(f"- {rule}" for rule in rules)
        return f"不可覆盖的商品图规则：\n{rule_text}"
