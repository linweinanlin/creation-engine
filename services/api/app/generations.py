import logging
import os
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from typing import Any, Dict, Mapping, Optional
from PIL import Image

from .diagnostics import log_exception, redact_error_message
from .media import MediaStore
from .providers.base import GeneratedImage, ImageGenerationRequest, ImageProvider, InlineImage, ProviderError
from .promotion_layout import (
    PromotionLayout,
    compose_promotion,
    is_layout_only_update,
    png_bytes,
    product_cutout,
    product_geometry,
    promotion_background_prompt,
)
from .prompt_policy import ImagePromptPolicy
from .quality import (
    QualityReport,
    QualityReviewError,
    QualityReviewRequest,
    QualityReviewResult,
    validate_quality_report,
)
from .request_briefs import (
    RequestBrief,
    compile_request_text,
    normalize_direct_brief,
    request_brief_from_mapping,
)
from .repositories import AgentRepository, RootSourceResolutionError
from .schemas import GenerationView
from .white_background import LOCAL_WHITE_MODEL, compose_white_background


logger = logging.getLogger(__name__)


_SIZES: Dict[str, Dict[str, str]] = {
    "2K": {
        "1:1": "2048x2048",
        "3:4": "1728x2304",
        "4:3": "2304x1728",
        "16:9": "2560x1440",
        "9:16": "1440x2560",
    },
    "1K": {
        "1:1": "1024x1024",
        "3:4": "768x1024",
        "4:3": "1024x768",
        "16:9": "1152x648",
        "9:16": "648x1152",
    },
}

_SEVERITY_RANK = {"MINOR": 0, "MAJOR": 1, "CRITICAL": 2}
_SEVERITY_LABELS = {"MINOR": "轻微缺陷", "MAJOR": "主要缺陷", "CRITICAL": "严重缺陷"}
_FAILURE_DIRECTIONS = {
    "PRODUCT_STRUCTURE": ("商品结构异常", "补充清晰的商品原图并说明必须保留的部件"),
    "HAND_ANATOMY": ("手部结构异常", "改用无手部的展示方式，或明确手的姿势和位置"),
    "HUMAN_ANATOMY": ("人物肢体异常", "改用无人物的展示方式，或明确人物的姿势"),
    "TEXT_LOGO": ("文字或品牌标识异常", "提供清晰的包装或标识，并说明哪些文字应保留"),
    "COLOR_MATERIAL": ("颜色或材质异常", "补充商品颜色和材质参考，并明确保留要求"),
    "COMPOSITION": ("构图或版式异常", "明确商品位置、画面比例和留白范围"),
    "ARTIFACT": ("画面出现生成瑕疵", "指出需要清理的画面区域，或换一张边缘清晰的参考图"),
    "WATERMARK": ("画面出现额外水印", "换用无水印参考图，并明确需要留空的区域"),
    "UNREQUESTED_CHANGE": ("出现未要求的改动", "明确仅可修改的区域及必须保持的内容"),
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class _PromotionInputs:
    layout: PromotionLayout
    product: Image.Image
    style_reference: Optional[InlineImage]
    previous_background: Optional[GeneratedImage]


def _safe_message(error: Exception) -> str:
    secrets = (os.environ.get(name, "") for name in ("ARK_API_KEY", "ARK_AGENT_API_KEY", "ARK_IMAGE_API_KEY"))
    return redact_error_message(str(error), secrets) or "图片生成失败。"


class GenerationWorker:
    def __init__(
        self,
        repository: AgentRepository,
        media_store: MediaStore,
        image_provider: ImageProvider,
        quality_reviewer,
        prompt_policy: ImagePromptPolicy,
        learning_service,
    ):
        self.repository = repository
        self.media_store = media_store
        self.image_provider = image_provider
        self.quality_reviewer = quality_reviewer
        self.prompt_policy = prompt_policy
        self.learning_service = learning_service
        self._executor: Optional[ThreadPoolExecutor] = None
        self._lock = threading.Lock()

    def start(self) -> None:
        with self._lock:
            if self._executor is None:
                self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="image-generation")

    def submit(self, generation_id: str) -> Future:
        with self._lock:
            if self._executor is None:
                raise RuntimeError("generation worker is not running")
            return self._executor.submit(self._run, generation_id)

    def submit_quality_retry(self, generation_id: str) -> None:
        with self._lock:
            if self._executor is None:
                raise RuntimeError("generation worker is not running")
            if not self.repository.begin_quality_retry(generation_id):
                raise ValueError("只有质检异常且已有候选图的任务可以复检，且每个任务最多复检一次。")
            self._executor.submit(self._retry_quality, generation_id)

    def shutdown(self) -> None:
        with self._lock:
            executor = self._executor
            self._executor = None
        if executor is not None:
            executor.shutdown(wait=True, cancel_futures=False)

    def _run(self, generation_id: str) -> None:
        generation = self.repository.get_generation(generation_id)
        if generation.status != "QUEUED":
            return
        source = "LOCAL" if generation.model == LOCAL_WHITE_MODEL else "MODEL"
        generation = self.repository.update_generation(generation_id, status="RUNNING", quality_source=source)
        try:
            brief = self._request_brief(generation)
            root_asset_id = self.repository.resolve_root_source_asset_id(generation.id)
            if (generation.root_source_asset_id is not None
                    and generation.root_source_asset_id != root_asset_id):
                raise ValueError("persisted root does not match generation chain")
            root_asset = self.repository.get_asset(root_asset_id)
            if root_asset.session_id != generation.session_id:
                raise ValueError("root asset does not belong to generation session")
            root_image = self._inline_image(root_asset)
            if generation.model == LOCAL_WHITE_MODEL:
                self._run_local_white(generation, root_image)
                return
            previous_image = None
            reference_images = [root_image]
            if generation.parent_generation_id is not None:
                previous_asset = self.repository.get_asset(generation.source_asset_id)
                if previous_asset.session_id != generation.session_id:
                    raise ValueError("previous asset does not belong to generation session")
                if previous_asset.id != root_asset.id:
                    previous_image = self._inline_image(previous_asset)
                    reference_images.append(previous_image)
            style_image = None
            if brief.style_reference_asset_id is not None:
                asset = self.repository.get_asset(brief.style_reference_asset_id)
                if (asset.session_id != generation.session_id or asset.kind != "UPLOAD"
                        or asset.id in (root_asset.id, generation.source_asset_id)):
                    raise ValueError("invalid style reference for this generation")
                style_image = self._inline_image(asset)
                reference_images.append(style_image)
            initial_prompt = self.prompt_policy.build_initial(
                brief, has_previous=previous_image is not None
            )
            promotion = None
            if brief.promotion_layout is not None:
                product = product_cutout(root_image.data)
                size = tuple(map(int, generation.size.split("x")))
                product_geometry(brief.promotion_layout, product, size)
                call = self.repository.get_tool_call(generation.tool_call_id)
                user_text = self.repository.get_message(call.message_id).content
                cached_background = self._previous_promotion_background(generation, user_text)
                promotion = _PromotionInputs(brief.promotion_layout, product, style_image, cached_background)
                initial_prompt = promotion_background_prompt(
                    user_text, style_image is not None, self.prompt_policy.verified_promotion_guidance(),
                )
                if cached_background is not None:
                    initial_prompt = "沿用上一版背景，只重新排版用户要求的商品和促销图层。"
            first_attempt, first_output, first_result = self._generate_attempt(
                generation,
                1,
                generation.source_asset_id,
                initial_prompt,
                tuple(reference_images),
                promotion=promotion,
            )
            first_review = self._review_attempt(
                generation,
                first_attempt["id"],
                root_image,
                previous_image,
                InlineImage(first_result.data, first_result.media_type),
                brief,
                initial_prompt,
                provider_ai_label=first_result.provider_ai_label,
                style_reference=style_image,
                layout_measurements=first_attempt.get("layout_measurements"),
            )
            if first_review.report.passed:
                self._complete_passed(generation_id, first_output.id, first_result.provider_request_id,
                                      first_review.report.score, 1)
                return

            self.learning_service.record_quality_failure(generation_id, first_review.report)
            self.repository.update_generation(
                generation_id,
                quality_status="REPAIRING",
                quality_score=first_review.report.score,
            )
            repair_prompt = self.prompt_policy.build_repair(
                brief,
                first_review.report,
                has_previous=previous_image is not None,
            )
            repair_images = tuple(reference_images) + (
                InlineImage(first_result.data, first_result.media_type),
            )
            if promotion is not None:
                promotion = replace(promotion, previous_background=None)
                background_fixes = "；".join(defect.repair_instruction for defect in first_review.report.defects)
                if not background_fixes:
                    background_fixes = "重新安排布景和留白，使前景商品与背景清晰分离。"
                repair_prompt = promotion_background_prompt(
                    user_text, style_image is not None,
                    "商品和文字图层由程序合成。保留已符合要求的配色、光线和布景，只修未通过的背景区域。"
                    "只参考与空背景有关的纠正意见：" + background_fixes,
                )
            second_attempt, second_output, second_result = self._generate_attempt(
                generation,
                2,
                first_output.id,
                repair_prompt,
                repair_images,
                promotion=promotion,
            )
            second_review = self._review_attempt(
                generation,
                second_attempt["id"],
                root_image,
                previous_image,
                InlineImage(second_result.data, second_result.media_type),
                brief,
                repair_prompt,
                provider_ai_label=second_result.provider_ai_label,
                style_reference=style_image,
                layout_measurements=second_attempt.get("layout_measurements"),
            )
            if second_review.report.passed:
                self._complete_passed(generation_id, second_output.id,
                                      second_result.provider_request_id,
                                      second_review.report.score, 2)
                return
            self.learning_service.record_quality_failure(generation_id, second_review.report)
            self._fail_review(generation_id, second_review.report)
        except RootSourceResolutionError as error:
            self._root_source_error(generation_id, error)
        except QualityReviewError:
            self._quality_error(generation_id)
        except ProviderError as error:
            self.repository.update_generation(
                generation_id,
                status="FAILED",
                quality_status="ERROR",
                quality_score=None,
                error_code=error.code,
                error_message=_safe_message(error),
                provider_request_id=error.request_id,
                completed_at=_now(),
            )
        except Exception as error:
            log_exception(logger, f"Generation {generation_id} failed unexpectedly", error)
            self.repository.update_generation(
                generation_id, status="FAILED", quality_status="ERROR", quality_score=None,
                error_code="LOCAL_FAILURE",
                error_message="本地生成流程失败，请检查图片文件和磁盘空间。", completed_at=_now(),
            )

    def _quality_error(self, generation_id: str) -> None:
        self.repository.update_generation(
            generation_id, status="FAILED", quality_status="ERROR", quality_score=None,
            error_code="QUALITY_REVIEW_ERROR",
            error_message="自动质检未完成，可以使用原候选图复检一次。",
            completed_at=_now(),
        )

    def _root_source_error(self, generation_id: str, error: RootSourceResolutionError) -> None:
        self.repository.update_generation(
            generation_id, status="FAILED", quality_source="LEGACY", quality_status="UNREVIEWED", quality_score=None,
            error_code="LEGACY_ROOT_UNRESOLVED", error_message=f"{error}。", completed_at=_now(),
        )

    def _fail_review(self, generation_id: str, report: QualityReport) -> None:
        unfinished = sum(check.status != "PASS" for check in report.requirement_checks)
        if report.defects:
            defect = max(report.defects, key=lambda item: (_SEVERITY_RANK[item.severity], item.code))
            reason, direction = _FAILURE_DIRECTIONS[defect.code]
            reason = f"{_SEVERITY_LABELS[defect.severity]}：{reason}"
        else:
            failed_preservation = next((check for check in report.preservation_checks if check.status == "FAIL"), None)
            if failed_preservation:
                reason, direction = _FAILURE_DIRECTIONS[failed_preservation.code]
                reason = f"商品保持要求未通过：{reason}"
            elif unfinished:
                reason, direction = "修改要求未通过", "补充优先修改的位置、目标及验收标准"
            else:
                reason, direction = "质检评分未达到交付标准", "简化修改要求或提供更清晰的参考图"
        self.repository.update_generation(
            generation_id, status="FAILED", quality_status="FAILED", quality_score=report.score,
            error_code="QUALITY_GATE_FAILED",
            error_message=f"{reason}。{unfinished} 项要求未完成。下一步可以{direction}。", completed_at=_now(),
        )

    def _previous_promotion_background(self, generation: GenerationView, user_text: str) -> Optional[GeneratedImage]:
        if not generation.parent_generation_id or not is_layout_only_update(user_text):
            return None
        previous = self.repository.get_generation(generation.parent_generation_id)
        if previous.session_id != generation.session_id or not previous.design:
            return None
        scene = next((layer for layer in previous.design["layers"] if layer["id"] == "scene"), None)
        if not scene:
            return None
        asset = self.repository.get_asset_by_opaque_name(scene["sourceUrl"].rsplit("/", 1)[-1])
        if asset.session_id != generation.session_id:
            raise ValueError("scene does not belong to generation session")
        background = self._inline_image(asset)
        return GeneratedImage(background.data, background.media_type,
                              provider_ai_label=previous.design.get("providerAiLabel", False))

    def _retry_quality(self, generation_id: str) -> None:
        generation = self.repository.get_generation(generation_id)
        try:
            attempt = next(item for item in reversed(self.repository.list_generation_attempts(generation_id))
                           if item["status"] == "COMPLETED" and item["output_asset_id"] == generation.output_asset_id)
            brief = self._request_brief(generation)
            root_id = self.repository.resolve_root_source_asset_id(generation_id)
            root = self._inline_image(self.repository.get_asset(root_id))
            previous = None
            if generation.parent_generation_id and generation.source_asset_id != root_id:
                previous = self._inline_image(self.repository.get_asset(generation.source_asset_id))
            style = self._inline_image(self.repository.get_asset(brief.style_reference_asset_id)) if brief.style_reference_asset_id else None
            candidate = self._inline_image(self.repository.get_asset(generation.output_asset_id))
            design = generation.design or {}
            result = self._review_attempt(
                generation, attempt["id"], root, previous, candidate, brief, attempt["prompt"],
                provider_ai_label=design.get("providerAiLabel", getattr(self.image_provider, "adds_ai_label", False)),
                style_reference=style, layout_measurements=design.get("measurements"),
            )
            if result.report.passed:
                self._complete_passed(
                    generation_id, generation.output_asset_id, result.provider_request_id,
                    result.report.score, generation.attempt_count,
                )
                return
            self.learning_service.record_quality_failure(generation_id, result.report)
            self._fail_review(generation_id, result.report)
        except RootSourceResolutionError as error:
            self._root_source_error(generation_id, error)
        except Exception as error:
            log_exception(logger, f"Quality retry for generation {generation_id} failed", error)
            self._quality_error(generation_id)

    def _generate_attempt(
        self, generation: GenerationView, attempt_number: int,
        input_asset_id: str, prompt: str, source_images, *, promotion: Optional[_PromotionInputs] = None,
    ):
        attempt = self.repository.create_generation_attempt(
            generation.id, attempt_number, input_asset_id, prompt, status="RUNNING"
        )
        self.repository.update_generation(
            generation.id,
            attempt_count=attempt_number,
            quality_status="PENDING" if attempt_number == 1 else "REPAIRING",
        )
        design = None
        try:
            if generation.model == LOCAL_WHITE_MODEL:
                result = compose_white_background(source_images[0].data, int(generation.size.split("x")[0]))
            else:
                inputs = source_images
                if promotion is not None:
                    inputs = (promotion.style_reference,) if promotion.style_reference else ()
                cached = promotion.previous_background if promotion else None
                result = cached or self.image_provider.generate(
                    ImageGenerationRequest(
                        prompt=prompt,
                        source_images=tuple(inputs),
                        size=generation.size,
                        output_format=generation.output_format,
                    )
                )
                if promotion is not None:
                    size = tuple(map(int, generation.size.split("x")))
                    composition = compose_promotion(
                        promotion.layout, promotion.product, result.data, size,
                        provider_ai_label=result.provider_ai_label,
                    )
                    layers = list(composition.layers)
                    for layer in layers:
                        if layer["id"] == "scene":
                            image = composition.background
                        elif layer["id"] == "product":
                            image = promotion.product
                        else:
                            continue
                        asset = self.media_store.save_generated(generation.session_id, png_bytes(image), "image/png")
                        layer["sourceUrl"] = "/editor-media/" + asset.opaque_name
                    design = {
                        "id": generation.id,
                        "title": "电商促销主图",
                        "width": size[0], "height": size[1],
                        "version": 1, "reviewStatus": "DRAFT",
                        "layers": layers, "measurements": composition.checks,
                        "providerAiLabel": result.provider_ai_label,
                    }
                    result = GeneratedImage(
                        png_bytes(composition.image), "image/png",
                        result.provider_request_id, result.provider_ai_label,
                    )
            output = self.media_store.save_generated(
                generation.session_id, result.data, result.media_type
            )
        except Exception as error:
            request_id = error.request_id if isinstance(error, ProviderError) else None
            self.repository.complete_generation_attempt(
                attempt["id"], status="FAILED", provider_request_id=request_id
            )
            raise
        completed = self.repository.complete_generation_attempt(
            attempt["id"],
            status="COMPLETED",
            output_asset_id=output.id,
            provider_request_id=result.provider_request_id,
        )
        self.repository.update_generation(
            generation.id,
            output_asset_id=output.id,
            provider_request_id=result.provider_request_id,
            attempt_count=attempt_number,
            design=design,
        )
        if design is not None:
            completed["layout_measurements"] = design["measurements"]
        return completed, output, result

    def _review_attempt(
        self, generation: GenerationView, attempt_id: str,
        source: InlineImage, previous: Optional[InlineImage], candidate: InlineImage,
        brief: RequestBrief, generation_prompt: str, *, provider_ai_label: bool = False,
        style_reference: Optional[InlineImage] = None,
        layout_measurements: Optional[Dict[str, float]] = None,
    ):
        self.repository.update_generation(generation.id, quality_source="MODEL", quality_status="REVIEWING")
        result = self.quality_reviewer.review(
            QualityReviewRequest(
                source=source,
                candidate=candidate,
                user_request=generation.prompt,
                generation_prompt=generation_prompt,
                previous=previous,
                request_brief=brief.to_dict(),
                provider_ai_label=provider_ai_label,
                style_reference=style_reference,
                layout_measurements=layout_measurements,
            )
        )
        return self._store_review(generation.id, attempt_id, brief, result)

    def _run_local_white(self, generation: GenerationView, source: InlineImage) -> None:
        self._generate_attempt(
            generation, 1, generation.source_asset_id, generation.prompt, (source,)
        )
        self.repository.update_generation(
            generation.id, status="COMPLETED", quality_status="UNREVIEWED", completed_at=_now(),
        )

    def _store_review(self, generation_id: str, attempt_id: str, brief: RequestBrief, result: QualityReviewResult):
        report = validate_quality_report(
            result.report,
            required_requirement_ids=tuple(item.id for item in brief.required_changes),
        )
        self.repository.create_quality_review(
            generation_id,
            attempt_id,
            verdict="PASSED" if report.passed else "FAILED",
            score=report.score,
            defects=[asdict(defect) for defect in report.defects],
            requirement_checks=[asdict(item) for item in report.requirement_checks],
            preservation_checks=[asdict(item) for item in report.preservation_checks],
            summary=report.summary,
            reviewer_request_id=result.provider_request_id,
        )
        return QualityReviewResult(report, result.provider_request_id)

    def _inline_image(self, asset) -> InlineImage:
        path = self.media_store.resolve_registered(asset.opaque_name)
        return InlineImage(path.read_bytes(), asset.media_type)

    @staticmethod
    def _request_brief(generation: GenerationView) -> RequestBrief:
        if generation.request_brief is not None:
            return request_brief_from_mapping(generation.request_brief)
        return normalize_direct_brief(
            {"prompt": generation.prompt, "aspect_ratio": generation.aspect_ratio},
            default_aspect_ratio=generation.aspect_ratio,
        )

    def _complete_passed(
        self, generation_id: str, output_asset_id: str,
        provider_request_id: Optional[str], score: int, attempt_count: int,
    ) -> None:
        self.repository.update_generation(
            generation_id,
            status="COMPLETED",
            quality_status="PASSED",
            quality_score=score,
            attempt_count=attempt_count,
            output_asset_id=output_asset_id,
            provider_request_id=provider_request_id,
            error_code=None,
            error_message=None,
            completed_at=_now(),
        )


class GenerationService:
    def __init__(
        self,
        repository: AgentRepository,
        worker: GenerationWorker,
        image_model: str,
    ):
        self.repository = repository
        self.worker = worker
        self.image_model = image_model

    def enqueue(
        self,
        tool_call_id: str,
        source_asset_id: str,
        prompt: str,
        aspect_ratio: str,
        parent_generation_id: Optional[str] = None,
        *,
        resolution: str = "2K",
        skill_version: Optional[str] = None,
        request_brief: Optional[Mapping[str, Any]] = None,
        local_white_background: bool = False,
    ) -> GenerationView:
        brief = (
            request_brief_from_mapping(request_brief)
            if request_brief is not None
            else normalize_direct_brief(
                {"prompt": prompt, "aspect_ratio": aspect_ratio},
                default_aspect_ratio=aspect_ratio,
            )
        )
        if brief.aspect_ratio != aspect_ratio:
            raise ValueError("request brief aspect ratio does not match generation")
        if resolution not in _SIZES or brief.aspect_ratio not in _SIZES[resolution]:
            raise ValueError("unsupported image size or aspect ratio")
        tool_call = self.repository.get_tool_call(tool_call_id)
        source = self.repository.get_asset(source_asset_id)
        if source.session_id != tool_call.session_id:
            raise ValueError("source asset does not belong to tool session")
        if parent_generation_id:
            parent = self.repository.get_generation(parent_generation_id)
            if parent.session_id != tool_call.session_id:
                raise ValueError("parent generation does not belong to tool session")
            root_source_asset_id = self.repository.resolve_root_source_asset_id(parent.id)
        else:
            root_source_asset_id = source.id
        root_asset = self.repository.get_asset(root_source_asset_id)
        if root_asset.session_id != tool_call.session_id:
            raise ValueError("root asset does not belong to tool session")
        if brief.style_reference_asset_id is not None:
            reference = self.repository.get_asset(brief.style_reference_asset_id)
            if (reference.session_id != tool_call.session_id or reference.kind != "UPLOAD"
                    or reference.id in (source.id, root_asset.id) or local_white_background):
                raise ValueError("风格参考图必须是当前会话中独立上传的图片。")
        generation = self.repository.create_generation(
            tool_call.session_id,
            tool_call_id,
            source_asset_id,
            prompt=compile_request_text(brief),
            model=LOCAL_WHITE_MODEL if local_white_background else self.image_model,
            aspect_ratio=brief.aspect_ratio,
            size=_SIZES[resolution][brief.aspect_ratio],
            output_format="png",
            parent_generation_id=parent_generation_id,
            skill_version=skill_version,
            root_source_asset_id=root_source_asset_id,
            request_brief=brief.to_dict(),
        )
        self.worker.submit(generation.id)
        return generation

    def retry(
        self, generation_id: str, tool_call_id: str, *,
        skill_version: Optional[str] = None,
    ) -> GenerationView:
        original = self.repository.get_generation(generation_id)
        tool_call = self.repository.get_tool_call(tool_call_id)
        if original.session_id != tool_call.session_id:
            raise ValueError("generation does not belong to tool session")
        if original.status != "FAILED":
            raise ValueError("only failed generations may be retried")
        resolution = "1K" if original.size in _SIZES["1K"].values() else "2K"
        return self.enqueue(
            tool_call_id,
            original.source_asset_id,
            original.prompt,
            original.aspect_ratio,
            parent_generation_id=original.id,
            resolution=resolution,
            skill_version=skill_version or original.skill_version,
            request_brief=original.request_brief,
            local_white_background=original.model == LOCAL_WHITE_MODEL,
        )

    def retry_quality(self, generation_id: str) -> GenerationView:
        self.repository.get_generation(generation_id)
        self.worker.submit_quality_retry(generation_id)
        return self.repository.get_generation(generation_id)
