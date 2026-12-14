import io
import json
import logging
from dataclasses import dataclass, replace
from typing import Any, Dict, Optional, Tuple

from PIL import Image, ImageChops, ImageOps, ImageStat

from .diagnostics import log_exception
from .providers.base import AgentCompletionRequest, AgentMessage, AgentProvider, InlineImage
from .hero_images import HERO_CLAIMS, HERO_LAYOUT
from .request_briefs import MAX_BRIEF_REQUIREMENTS, STYLE_REFERENCE_REQUIREMENT


logger = logging.getLogger(__name__)

PASS_SCORE = 85
ALLOWED_DEFECT_CODES = (
    "PRODUCT_STRUCTURE",
    "HAND_ANATOMY",
    "HUMAN_ANATOMY",
    "TEXT_LOGO",
    "COLOR_MATERIAL",
    "COMPOSITION",
    "ARTIFACT",
    "WATERMARK",
)
ALLOWED_SEVERITIES = ("MINOR", "MAJOR", "CRITICAL")
REQUIREMENT_STATUSES = ("PASS", "PARTIAL", "FAIL")
PRESERVATION_CODES = (
    "PRODUCT_STRUCTURE",
    "TEXT_LOGO",
    "COLOR_MATERIAL",
    "UNREQUESTED_CHANGE",
)
PRESERVATION_STATUSES = ("PASS", "FAIL")


class QualityReviewError(ValueError):
    pass


@dataclass(frozen=True)
class QualityDefect:
    code: str
    severity: str
    region: str
    evidence: str
    repair_instruction: str


@dataclass(frozen=True)
class RequirementCheck:
    requirement_id: str
    status: str
    evidence: str


@dataclass(frozen=True)
class PreservationCheck:
    code: str
    status: str
    evidence: str


@dataclass(frozen=True)
class QualityReport:
    passed: bool
    score: int
    defects: Tuple[QualityDefect, ...]
    summary: str
    requirement_checks: Tuple[RequirementCheck, ...] = ()
    preservation_checks: Tuple[PreservationCheck, ...] = ()


@dataclass(frozen=True)
class QualityReviewRequest:
    source: InlineImage
    candidate: InlineImage
    user_request: str
    generation_prompt: str
    previous: Optional[InlineImage] = None
    request_brief: Optional[Dict[str, Any]] = None
    provider_ai_label: bool = False
    style_reference: Optional[InlineImage] = None
    layout_measurements: Optional[Dict[str, float]] = None


@dataclass(frozen=True)
class QualityReviewResult:
    report: QualityReport
    provider_request_id: Optional[str] = None


def _visually_duplicate(candidate: InlineImage, reference: InlineImage) -> bool:
    if candidate.data == reference.data:
        return True

    thumbnails = []
    aspect_ratios = []
    try:
        for item in (candidate, reference):
            with Image.open(io.BytesIO(item.data)) as image:
                oriented = ImageOps.exif_transpose(image)
                aspect_ratios.append(oriented.width / oriented.height)
                thumbnail = oriented.convert("RGBA").resize((64, 64), Image.Resampling.LANCZOS)
                # Compositing transparency avoids measuring invisible RGB pixels.
                preview = Image.new("RGB", thumbnail.size, "white")
                preview.paste(thumbnail, mask=thumbnail.getchannel("A"))
                thumbnails.append(preview)
    except (OSError, ValueError, Image.DecompressionBombError):
        return False
    if min(aspect_ratios) / max(aspect_ratios) < 0.92:
        return False

    difference = ImageChops.difference(*thumbnails)
    mean_difference = sum(ImageStat.Stat(difference).mean) / 3
    unchanged_pixels = sum(max(pixel) <= 12 for pixel in difference.getdata())
    return mean_difference <= 5 or unchanged_pixels >= 0.95 * 64 * 64


def _object(value: Any, keys: set, label: str) -> Dict[str, Any]:
    if not isinstance(value, dict) or set(value) != keys:
        raise QualityReviewError(f"{label}字段无效")
    return value


def _text(value: Any, label: str, maximum: int = 500) -> str:
    if not isinstance(value, str):
        raise QualityReviewError(f"{label}必须是文本")
    normalized = value.strip()
    if not 1 <= len(normalized) <= maximum:
        raise QualityReviewError(f"{label}长度无效")
    return normalized


def validate_quality_report(
    report: QualityReport,
    *,
    required_requirement_ids: Tuple[str, ...],
    pass_score: int = PASS_SCORE,
) -> QualityReport:
    if len(set(required_requirement_ids)) != len(required_requirement_ids):
        raise QualityReviewError("请求合同包含重复要求 ID")
    actual_ids = tuple(item.requirement_id for item in report.requirement_checks)
    if len(actual_ids) != len(set(actual_ids)) or set(actual_ids) != set(required_requirement_ids):
        raise QualityReviewError("质检必须且只能覆盖每个要求 ID 一次")
    if any(item.status not in REQUIREMENT_STATUSES for item in report.requirement_checks):
        raise QualityReviewError("要求检查状态无效")
    preservation_codes = tuple(item.code for item in report.preservation_checks)
    if (len(preservation_codes) != len(set(preservation_codes))
            or set(preservation_codes) != set(PRESERVATION_CODES)):
        raise QualityReviewError("质检必须且只能覆盖四项商品保持检查")
    if any(item.status not in PRESERVATION_STATUSES for item in report.preservation_checks):
        raise QualityReviewError("商品保持检查状态无效")
    has_critical = any(defect.severity == "CRITICAL" for defect in report.defects)
    gate_passed = (
        report.score >= pass_score
        and all(item.status == "PASS" for item in report.requirement_checks)
        and all(item.status == "PASS" for item in report.preservation_checks)
        and not has_critical
    )
    if report.passed != gate_passed:
        raise QualityReviewError("质检结论与逐项证据、评分或严重缺陷矛盾")
    return report


def parse_quality_report(
    text: str,
    *,
    required_requirement_ids: Tuple[str, ...] = (),
    pass_score: int = PASS_SCORE,
) -> QualityReport:
    try:
        raw = json.loads(text)
    except (TypeError, json.JSONDecodeError) as error:
        raise QualityReviewError("质检结果不是有效 JSON") from error
    payload = _object(
        raw,
        {
            "passed", "score", "requirement_checks", "preservation_checks",
            "defects", "summary",
        },
        "质检结果",
    )
    passed = payload["passed"]
    score = payload["score"]
    defects_raw = payload["defects"]
    requirement_checks_raw = payload["requirement_checks"]
    preservation_checks_raw = payload["preservation_checks"]
    if type(passed) is not bool:
        raise QualityReviewError("passed 必须是布尔值")
    if type(score) is not int or not 0 <= score <= 100:
        raise QualityReviewError("score 必须是 0 到 100 的整数")
    if not isinstance(defects_raw, list) or len(defects_raw) > 20:
        raise QualityReviewError("defects 数量无效")
    if not isinstance(requirement_checks_raw, list) or len(requirement_checks_raw) > MAX_BRIEF_REQUIREMENTS:
        raise QualityReviewError("requirement_checks 数量无效")
    if not isinstance(preservation_checks_raw, list) or len(preservation_checks_raw) > 4:
        raise QualityReviewError("preservation_checks 数量无效")

    requirement_checks = []
    for raw_check in requirement_checks_raw:
        check = _object(
            raw_check, {"requirement_id", "status", "evidence"}, "要求检查"
        )
        if check["status"] not in REQUIREMENT_STATUSES:
            raise QualityReviewError("要求检查状态无效")
        requirement_checks.append(RequirementCheck(
            requirement_id=_text(check["requirement_id"], "requirement_id", 100),
            status=check["status"],
            evidence=_text(check["evidence"], "requirement evidence"),
        ))

    preservation_checks = []
    for raw_check in preservation_checks_raw:
        check = _object(raw_check, {"code", "status", "evidence"}, "商品保持检查")
        if check["code"] not in PRESERVATION_CODES:
            raise QualityReviewError("商品保持代码无效")
        if check["status"] not in PRESERVATION_STATUSES:
            raise QualityReviewError("商品保持状态无效")
        preservation_checks.append(PreservationCheck(
            code=check["code"],
            status=check["status"],
            evidence=_text(check["evidence"], "preservation evidence"),
        ))

    defects = []
    for raw_defect in defects_raw:
        defect = _object(
            raw_defect,
            {"code", "severity", "region", "evidence", "repair_instruction"},
            "缺陷",
        )
        code = defect["code"]
        severity = defect["severity"]
        if code not in ALLOWED_DEFECT_CODES:
            raise QualityReviewError("缺陷代码不在白名单")
        if severity not in ALLOWED_SEVERITIES:
            raise QualityReviewError("缺陷严重程度无效")
        defects.append(
            QualityDefect(
                code=code,
                severity=severity,
                region=_text(defect["region"], "region"),
                evidence=_text(defect["evidence"], "evidence"),
                repair_instruction=_text(defect["repair_instruction"], "repair_instruction"),
            )
        )

    report = QualityReport(
        passed=passed,
        score=score,
        defects=tuple(defects),
        summary=_text(payload["summary"], "summary"),
        requirement_checks=tuple(requirement_checks),
        preservation_checks=tuple(preservation_checks),
    )
    return validate_quality_report(
        report,
        required_requirement_ids=required_requirement_ids,
        pass_score=pass_score,
    )


class ImageQualityReviewer:
    def __init__(self, provider: AgentProvider, *, pass_score: int = PASS_SCORE):
        self.provider = provider
        self.pass_score = pass_score

    def review(self, request: QualityReviewRequest) -> QualityReviewResult:
        defect_codes = " | ".join(ALLOWED_DEFECT_CODES)
        try:
            required_changes = (
                request.request_brief or {}
            ).get("required_changes", [])
            requirement_ids = tuple(item["id"] for item in required_changes)
            if any(not isinstance(item, str) or not item for item in requirement_ids):
                raise ValueError("invalid requirement id")
        except (KeyError, TypeError, AttributeError, ValueError) as error:
            raise QualityReviewError("结构化请求合同无效") from error
        image_roles = "第一张图是原始商品。"
        inputs = (request.source,)
        if request.previous is not None:
            image_roles += "第2张图是上一版成品。"
            inputs += (request.previous,)
        if request.style_reference is not None:
            image_roles += (
                f"第{len(inputs) + 1}张图是风格参考，只用于对照用户选择的版式、配色、边框、光影和信息层级。"
            )
            inputs += (request.style_reference,)
        image_roles += f"第{len(inputs) + 1}张图是候选成品。"
        images = inputs + (request.candidate,)
        provider_label_rule = (
            "成品由方舟按配置带有右下角标准「AI 生成」标识。仅该标识不计入缺陷、"
            "不扣分，不判为未要求改动，也不建议擦除。将清单中的禁止水印要求用于额外水印、签名和文字。"
            if request.provider_ai_label else ""
        )
        hero_rules = ""
        if STYLE_REFERENCE_REQUIREMENT in requirement_ids:
            hero_rules += (
                "核对候选图是否用真实商品实现用户点名的参考元素。证据必须说明哪些元素落实、哪些遗漏。"
                "以用户文字为准。若只复制参考图，或把参考图商品、店名、原价、日期、营销承诺原样带入，"
                "且用户未明确要求使用这些真实信息，style-reference 必须为 FAIL。"
            )
        if HERO_LAYOUT in requirement_ids:
            hero_rules += (
                "主图重设计需在缩略图尺度比较候选图和原图，重做时也比较上一版。"
                "对比商品位置/占比、背景/光线组织、看点展示三个维度，证据写明实质变化的项目。"
                "若少于两项有实质变化，或看不出主要看点，hero-layout 必须为 FAIL。"
                "裁剪、整体缩放、微调色温和删改画外字不能单独凑成新的版式。"
            )
        if HERO_CLAIMS in requirement_ids:
            hero_rules += (
                "逐项核对候选图的新增营销文字和暗示的功效、活动信息。"
                "只有清单中引用的用户事实或参考图上清楚可辨的真实包装内容可以作为依据。"
                "生图提示词和参考图画外广告语都不是事实来源。"
                "存在无法验证的营销断言时，hero-claims 必须为 FAIL，并指出具体内容。"
            )
        completion_request = AgentCompletionRequest(
            messages=(
                AgentMessage(
                    role="system",
                    content=(
                        f"你是严格的电商商品图质量检查器。{image_roles}"
                        f"{provider_label_rule}"
                        f"{hero_rules}"
                        "只返回一个 JSON 对象，不得调用工具、输出 Markdown、代码围栏或解释推理。"
                        "JSON 必须且只能包含 passed、score、requirement_checks、"
                        "preservation_checks、defects、summary 六个顶层字段："
                        "{\"passed\":false,\"score\":0,\"requirement_checks\":[{"
                        "\"requirement_id\":\"req-1\",\"status\":\"FAIL\",\"evidence\":\"可见证据\"}],"
                        "\"preservation_checks\":[{\"code\":\"PRODUCT_STRUCTURE\","
                        "\"status\":\"PASS\",\"evidence\":\"可见证据\"}],"
                        "\"defects\":[{\"code\":\"ARTIFACT\","
                        "\"severity\":\"CRITICAL\",\"region\":\"具体区域\","
                        "\"evidence\":\"可见证据\",\"repair_instruction\":\"只修什么\"}],"
                        "\"summary\":\"发布结论\"}。"
                        f"code 只能是 {defect_codes}；severity 只能是 MINOR、MAJOR、CRITICAL。"
                        f"要求 ID 必须且只能覆盖 {list(requirement_ids)} 各一次，"
                        "状态只能 PASS、PARTIAL、FAIL。商品保持代码必须且只能包含 "
                        f"{list(PRESERVATION_CODES)} 各一次，状态只能 PASS 或 FAIL。"
                        f"只有 score >= {self.pass_score}、所有要求为 PASS、所有保持项为 PASS "
                        "且不存在 CRITICAL 缺陷时 passed 才能为 true。"
                        "不得添加任何其他字段。"
                    ),
                ),
                AgentMessage(
                    role="user",
                    content=(
                        f"原始要求：{request.user_request}\n实际生图提示：{request.generation_prompt}\n"
                        f"结构化请求合同：{json.dumps(request.request_brief, ensure_ascii=False) if request.request_brief else '无'}\n"
                        + (f"程序按成图图层测得的几何（百分比和像素）：{request.layout_measurements}。"
                           "依据这些实测比例检查对应要求。主体与参考风格等必须独立看图核验。\n"
                           if request.layout_measurements is not None else "")
                        +
                        "检查商品结构、手部和人体、文字品牌、颜色材质、构图、生成瑕疵及水印。"
                    ),
                    images=images,
                ),
            ),
            tools=(),
        )
        try:
            completion = self.provider.complete(completion_request)
            if completion.tool_calls:
                raise QualityReviewError("质检器不得调用工具")
            report = parse_quality_report(
                completion.text,
                required_requirement_ids=requirement_ids,
                pass_score=self.pass_score,
            )
            if HERO_LAYOUT in requirement_ids and any(
                _visually_duplicate(request.candidate, reference) for reference in images[:-1]
            ):
                report = replace(
                    report, passed=False, score=min(report.score, self.pass_score - 1),
                    summary="主图与参考图相同，缺少新的视觉重点。",
                    requirement_checks=tuple(
                        replace(check, status="FAIL", evidence="候选图与参考图相同或仅有轻微视觉差异。")
                        if check.requirement_id == HERO_LAYOUT else check
                        for check in report.requirement_checks
                    ),
                )
            if (STYLE_REFERENCE_REQUIREMENT in requirement_ids and request.style_reference is not None
                    and _visually_duplicate(request.candidate, request.style_reference)):
                report = replace(
                    report, passed=False, score=min(report.score, self.pass_score - 1),
                    summary="输出与风格参考原图相同，未按描述设计商品主图。",
                    requirement_checks=tuple(
                        replace(check, status="FAIL", evidence="输出与风格参考图相同或仅有轻微视觉差异。")
                        if check.requirement_id == STYLE_REFERENCE_REQUIREMENT else check
                        for check in report.requirement_checks
                    ),
                )
        except QualityReviewError:
            raise
        except Exception as error:
            log_exception(logger, "Unexpected image quality review failure", error)
            raise QualityReviewError("视觉质检服务不可用") from error
        return QualityReviewResult(report, completion.provider_request_id)


class TestImageQualityReviewer:
    def review(self, request: QualityReviewRequest) -> QualityReviewResult:
        requirement_ids = tuple(
            item["id"] for item in (request.request_brief or {}).get("required_changes", [])
        )
        report = QualityReport(
            True,
            95,
            (),
            "本地测试质检通过",
            tuple(RequirementCheck(item, "PASS", "本地测试已完成") for item in requirement_ids),
            tuple(PreservationCheck(code, "PASS", "本地测试已保持") for code in PRESERVATION_CODES),
        )
        return QualityReviewResult(report, "local-test-review")
