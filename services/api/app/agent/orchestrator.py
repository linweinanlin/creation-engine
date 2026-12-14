import json
import re
from dataclasses import dataclass, replace
from threading import Lock
from typing import Any, Callable, Dict, List, Literal, Mapping, Optional, Tuple

from ..config import Settings
from ..generations import GenerationService
from ..hero_images import HERO_LAYOUT, WHITE_HERO, add_hero_requirements, add_style_reference, hero_type_for_request
from ..media import MediaStore
from ..promotion_layout import extract_promotion_layout
from ..providers.base import (
    AgentCompletionRequest,
    AgentMessage,
    AgentProvider,
    AgentToolCall,
    InlineImage,
    ProviderError,
)
from ..request_briefs import (
    BriefValidationError,
    Requirement,
    STYLE_REFERENCE_REQUIREMENT,
    compile_request_text,
    normalize_direct_brief,
    request_brief_from_mapping,
    requested_aspect_ratio,
    resolve_requirement_selection,
)
from ..repositories import AgentRepository
from ..schemas import AssetView, GenerationView, MessageView, ToolCallView
from .prompts import build_system_prompt
from .tools import FREE_TOOLS, PAID_TOOLS, TOOL_SCHEMAS, ToolPolicyError, validate_tool_arguments


@dataclass(frozen=True)
class AgentTurnResult:
    user_message: MessageView
    assistant_message: MessageView
    tool_calls: Tuple[ToolCallView, ...] = ()
    generation: Optional[GenerationView] = None
    learning_observations: Tuple[Dict[str, Any], ...] = ()


GenerationTarget = Tuple[Literal["edit", "retry"], str]


def explicit_edit_source(content: str) -> Optional[str]:
    match = re.match(r"^继续修改图片\s+([0-9a-f-]{36})\s*[：:]", content.strip())
    return match.group(1) if match else None


class AgentOrchestrator:
    MAX_TOOL_ROUNDS = 2

    def __init__(
        self,
        *,
        settings: Settings,
        repository: AgentRepository,
        media_store: MediaStore,
        generation_service: GenerationService,
        agent_provider: AgentProvider,
        learning_service: Optional[Any] = None,
    ):
        self.settings = settings
        self.repository = repository
        self.media_store = media_store
        self.generation_service = generation_service
        self.agent_provider = agent_provider
        self.learning_service = learning_service
        self._submission_locks = tuple(Lock() for _ in range(32))

    def submit_message(
        self,
        session_id: str,
        content: str,
        client_request_id: str,
        upload: Optional[AssetView] = None,
        *,
        local_white_background: bool = False,
        style_reference: Optional[AssetView] = None,
        generation_target: Optional[GenerationTarget] = None,
        prepare_uploads: Optional[Callable[[], Tuple[Optional[AssetView], Optional[AssetView]]]] = None,
    ) -> AgentTurnResult:
        with self._submission_locks[hash(client_request_id) % len(self._submission_locks)]:
            existing = self.repository.find_message_by_client_request(client_request_id)
            if existing is not None:
                if existing.session_id != session_id:
                    raise ValueError("这次请求的标识已用于其他会话。")
                return self._restore_turn(existing)
            if prepare_uploads is not None:
                upload, style_reference = prepare_uploads()
            return self._submit_message(
                session_id, content, client_request_id, upload,
                local_white_background=local_white_background, style_reference=style_reference,
                generation_target=generation_target,
            )

    def _submit_message(
        self, session_id: str, content: str, client_request_id: str, upload: Optional[AssetView],
        *, local_white_background: bool, style_reference: Optional[AssetView],
        generation_target: Optional[GenerationTarget],
    ) -> AgentTurnResult:
        if upload is not None:
            upload = self._owned_tool_resources(session_id, {"input_asset_id": upload.id})["input_asset_id"]
        if style_reference is not None:
            style_reference = self._owned_tool_resources(
                session_id, {"style_reference_asset_id": style_reference.id},
            )["style_reference_asset_id"]
        if style_reference is not None and (
            style_reference.kind != "UPLOAD"
            or upload is None or upload.id == style_reference.id or local_white_background
        ):
            raise ValueError("请使用当前会话的商品图和独立的风格参考图。")
        if local_white_background and (upload is None or upload.kind != "UPLOAD" or upload.media_type != "image/png"):
            raise ValueError("本地白底需要上传已抠出商品的透明底 PNG。")
        if generation_target is not None:
            self._validate_generation_target(session_id, generation_target)
        active_skill, skill_version = self._active_skill()
        user_message = self.repository.create_message(
            session_id, "USER", content.strip(), client_request_id, skill_version
        )
        if local_white_background and upload is not None:
            return self._submit_local_white_background(user_message, upload, skill_version)
        request = AgentCompletionRequest(
            messages=tuple(self._conversation_messages(
                session_id, user_message.id, upload, active_skill, style_reference=style_reference,
                generation_target=generation_target,
            )),
            tools=TOOL_SCHEMAS,
        )
        try:
            planned = self.agent_provider.complete(request)
        except ProviderError as error:
            return self._provider_failure(user_message, error)

        if not planned.tool_calls:
            assistant = self.repository.create_message(
                session_id, "ASSISTANT", self._visible_text(
                    planned.text.strip() or "请补充更具体的图片要求。", generation_target,
                ),
                skill_version=skill_version,
            )
            result = AgentTurnResult(
                user_message,
                assistant,
                learning_observations=planned.learning_observations,
            )
            self._process_learning(result)
            return result

        persisted_calls: List[ToolCallView] = []
        generation: Optional[GenerationView] = None
        conversation = request.messages
        current = planned
        observations = planned.learning_observations
        paid_count = 0
        free_count = 0
        tool_rounds = 0
        user_ratio = requested_aspect_ratio(user_message.content)
        selected_action, selected_job = generation_target or ("edit", explicit_edit_source(user_message.content))
        selected_tool, target_field = (
            ("retry_generation", "generation_id") if selected_action == "retry"
            else ("edit_previous_image", "source_generation_id")
        )
        while True:
            if not current.tool_calls:
                final_text = current.text.strip() or "已执行你的请求。"
                observations = current.learning_observations or observations
                break
            if tool_rounds >= self.MAX_TOOL_ROUNDS:
                final_text = "已停止额外工具调用；本轮最多允许两轮受控执行。"
                break
            try:
                normalized = self._validate_plan(
                    current.tool_calls,
                    prior_paid_count=paid_count,
                    prior_free_count=free_count,
                    product_asset_id=upload.id if upload is not None else None,
                    user_ratio=user_ratio,
                )
                if selected_job and any(
                    provider_call.name in PAID_TOOLS
                    and (provider_call.name != selected_tool or arguments.get(target_field) != selected_job)
                    for provider_call, arguments in normalized
                ):
                    raise ToolPolicyError("请使用当前选中的图片执行操作。")
            except ToolPolicyError as error:
                return self._reject_plan(
                    user_message,
                    current.tool_calls[0],
                    str(error),
                    previous_calls=tuple(persisted_calls),
                    generation=generation,
                )

            paid_count += sum(call.name in PAID_TOOLS for call in current.tool_calls)
            free_count += sum(call.name in FREE_TOOLS for call in current.tool_calls)
            tool_messages: List[AgentMessage] = []
            active_call: Optional[ToolCallView] = None
            try:
                for provider_call, arguments in normalized:
                    persisted = self.repository.create_tool_call(
                        session_id,
                        user_message.id,
                        provider_call.name,
                        arguments,
                    )
                    active_call = persisted
                    result, created_generation = self._execute_tool(
                        session_id, persisted, provider_call.name, arguments, skill_version,
                        user_text=user_message.content, style_reference=style_reference,
                    )
                    persisted = self.repository.complete_tool_call(persisted.id, result)
                    persisted_calls.append(persisted)
                    active_call = None
                    if created_generation is not None:
                        generation = created_generation
                    tool_messages.append(
                        AgentMessage(
                            role="tool",
                            content=json.dumps(result, ensure_ascii=False),
                            tool_call_id=provider_call.id,
                        )
                    )
            except (ToolPolicyError, ValueError, KeyError) as error:
                if active_call is not None:
                    call_view = active_call
                else:
                    provider_call, arguments = normalized[0]
                    call_view = self.repository.create_tool_call(
                        session_id, user_message.id, provider_call.name, arguments
                    )
                rejected = self.repository.complete_tool_call(
                    call_view.id, {"error": "POLICY_REJECTED"}, status="REJECTED"
                )
                assistant = self.repository.create_message(
                    session_id, "ASSISTANT", f"本轮工具调用已拒绝：{self._safe_reason(error)}。",
                    skill_version=skill_version,
                )
                return AgentTurnResult(
                    user_message,
                    assistant,
                    tuple(persisted_calls) + (rejected,),
                    generation,
                )

            assistant_tool_calls = tuple(
                {
                    "id": call_item.id,
                    "type": "function",
                    "function": {
                        "name": call_item.name,
                        "arguments": json.dumps(call_item.arguments, ensure_ascii=False),
                    },
                }
                for call_item in current.tool_calls
            )
            conversation = conversation + (
                AgentMessage(
                    role="assistant",
                    content=current.text,
                    tool_calls=assistant_tool_calls,
                ),
            ) + tuple(tool_messages)
            tool_rounds += 1
            try:
                current = self.agent_provider.complete(
                    AgentCompletionRequest(messages=conversation, tools=TOOL_SCHEMAS)
                )
                observations = current.learning_observations or observations
            except ProviderError:
                final_text = "任务已记录，但智能体暂时无法生成最终说明，请稍后查看任务状态。"
                break
        assistant = self.repository.create_message(
            session_id, "ASSISTANT", self._visible_text(final_text, generation_target), skill_version=skill_version
        )
        result = AgentTurnResult(
            user_message,
            assistant,
            tuple(persisted_calls),
            generation,
            observations,
        )
        self._process_learning(result)
        return result

    def _submit_local_white_background(
        self, user_message: MessageView, upload: AssetView, skill_version: Optional[str],
    ) -> AgentTurnResult:
        brief = normalize_direct_brief(
            {"instruction": "将已抠出的商品等比居中放在 1:1 纯白画布上。"},
            default_aspect_ratio="1:1",
        )
        call = self.repository.create_tool_call(
            user_message.session_id, user_message.id, "compose_white_background",
            {"input_asset_id": upload.id},
        )
        generation = self.generation_service.enqueue(
            call.id, upload.id, compile_request_text(brief), brief.aspect_ratio,
            skill_version=skill_version, request_brief=brief.to_dict(), local_white_background=True,
        )
        call = self.repository.complete_tool_call(call.id, {"generation_id": generation.id})
        assistant = self.repository.create_message(
            user_message.session_id, "ASSISTANT", "已提交本地白底合成。图片处理完成后可下载。",
            skill_version=skill_version,
        )
        return AgentTurnResult(user_message, assistant, (call,), generation)

    def _conversation_messages(
        self, session_id: str, current_message_id: str, upload: Optional[AssetView],
        active_skill: Optional[Dict[str, Any]] = None,
        *, style_reference: Optional[AssetView] = None,
        generation_target: Optional[GenerationTarget] = None,
    ) -> List[AgentMessage]:
        messages = [AgentMessage(role="system", content=build_system_prompt(active_skill))]
        for item in self.repository.list_messages(session_id, limit=40):
            role = item.role.lower()
            images = ()
            if item.id == current_message_id and upload is not None:
                path = self.media_store.resolve_registered(upload.opaque_name)
                images = (InlineImage(path.read_bytes(), upload.media_type),)
                content = f"{item.content}\n[系统已登记附件资源ID：{upload.id}]"
                if style_reference is not None:
                    reference_path = self.media_store.resolve_registered(style_reference.opaque_name)
                    images += (InlineImage(reference_path.read_bytes(), style_reference.media_type),)
                    content += (
                        "\n[第1张附件是商品原图。第2张附件是风格参考，只用于视觉设计。"
                        "用户描述决定借用哪些元素。不要复制参考图的商品、品牌、价格或广告承诺。]"
                    )
            else:
                content = item.content
            if item.id == current_message_id and generation_target is not None:
                action, generation_id = generation_target
                label = "重试" if action == "retry" else "修改"
                content += f"\n[系统已选择{label}目标 generation_id={generation_id}。回复时使用自然语言描述目标。]"
            messages.append(AgentMessage(role=role, content=content, images=images))
        return messages

    def _validate_plan(
        self,
        calls: Tuple[AgentToolCall, ...],
        *,
        prior_paid_count: int = 0,
        prior_free_count: int = 0,
        product_asset_id: Optional[str] = None,
        user_ratio: Optional[str] = None,
    ) -> List[Tuple[AgentToolCall, Dict[str, Any]]]:
        paid_count = prior_paid_count + sum(call.name in PAID_TOOLS for call in calls)
        free_count = prior_free_count + sum(call.name in FREE_TOOLS for call in calls)
        unknown_count = len(calls) - sum(call.name in PAID_TOOLS for call in calls) - sum(
            call.name in FREE_TOOLS for call in calls
        )
        if unknown_count:
            raise ToolPolicyError("包含未知工具")
        if paid_count > self.settings.max_paid_tools_per_turn:
            raise ToolPolicyError("一个回合最多执行一个付费图片工具")
        if free_count > self.settings.max_free_tools_per_turn:
            raise ToolPolicyError("一个回合最多执行三个免费工具")
        normalized = []
        for call in calls:
            arguments = call.arguments
            if (product_asset_id is not None and isinstance(arguments, dict)
                    and call.name in {"generate_product_image", "create_white_background"}):
                arguments = {**arguments, "input_asset_id": product_asset_id}
            if (user_ratio is not None and isinstance(arguments, dict)
                    and call.name in {"generate_product_image", "edit_previous_image"}):
                arguments = {**arguments, "aspect_ratio": user_ratio}
            normalized.append((call, validate_tool_arguments(call.name, arguments)))
        return normalized

    def _execute_tool(
        self,
        session_id: str,
        persisted_call: ToolCallView,
        name: str,
        arguments: Dict[str, Any],
        skill_version: Optional[str] = None,
        *,
        user_text: str = "",
        style_reference: Optional[AssetView] = None,
    ) -> Tuple[Dict[str, Any], Optional[GenerationView]]:
        resources = self._owned_tool_resources(session_id, arguments)
        if name == "list_generation_history":
            generations = self.repository.list_generations(session_id, arguments["limit"])
            result = {
                "items": [
                    {
                        "generation_id": item.id,
                        "status": item.status,
                        "quality_status": item.quality_status,
                        "has_candidate": bool(item.output_asset_id),
                        "aspect_ratio": item.aspect_ratio,
                        "created_at": item.created_at,
                    }
                    for item in generations
                ]
            }
            return result, None

        if name == "report_generation_defect":
            generation = resources["generation_id"]
            if self.learning_service is None or not hasattr(
                self.learning_service, "record_user_feedback"
            ):
                raise ToolPolicyError("学习服务暂时不可用")
            self.learning_service.record_user_feedback(
                generation.id,
                arguments["defect_code"],
                arguments["description"],
                persisted_call.message_id,
            )
            return {
                "recorded": True,
                "generation_id": generation.id,
                "defect_code": arguments["defect_code"],
            }, None

        if name == "propose_edit_requirements":
            source = resources["source_generation_id"]
            self._check_edit_source(session_id, source)
            try:
                brief = normalize_direct_brief(
                    {"requirements": arguments["requirements"]},
                    default_aspect_ratio=source.aspect_ratio,
                )
            except BriefValidationError as error:
                raise ToolPolicyError(str(error)) from error
            requirement_set = self.repository.create_edit_requirement_set(
                session_id,
                source.id,
                [
                    {
                        "id": item.id,
                        "category": item.category,
                        "label": item.label,
                        "instruction": item.instruction,
                        "acceptance_criteria": item.acceptance_criteria,
                    }
                    for item in brief.required_changes
                ],
            )
            return {
                "requirement_set_id": requirement_set["id"],
                "source_generation_id": source.id,
                "requirements": requirement_set["requirements"],
            }, None

        if name == "generate_product_image":
            asset = resources["input_asset_id"]
            if asset.kind != "UPLOAD":
                raise ToolPolicyError("请使用用户上传的商品图作为输入图片")
            try:
                brief = normalize_direct_brief(
                    arguments, default_aspect_ratio=arguments["aspect_ratio"]
                )
                hero_type = hero_type_for_request(user_text)
                if hero_type is not None:
                    brief = add_hero_requirements(brief, hero_type, user_text)
                if style_reference is not None:
                    brief = add_style_reference(brief, style_reference.id, user_text)
                if hero_type == "促销活动":
                    layout = extract_promotion_layout(user_text)
                    if layout is not None:
                        brief = replace(brief, promotion_layout=layout,
                                        aspect_ratio=requested_aspect_ratio(user_text) or "1:1")
            except ValueError as error:
                raise ToolPolicyError(str(error)) from error
            generation = self.generation_service.enqueue(
                persisted_call.id,
                asset.id,
                compile_request_text(brief),
                brief.aspect_ratio,
                skill_version=skill_version,
                request_brief=brief.to_dict(),
            )
        elif name == "create_white_background":
            asset = resources["input_asset_id"]
            hero_type = hero_type_for_request(user_text)
            instruction = arguments.get("instruction") or ""
            prompt = (
                "纯白背景，保留商品结构与包装信息，电商主图构图，自然接触阴影，"
                "不得改写品牌文字或商品颜色。"
            )
            if (hero_type is not None and hero_type != WHITE_HERO) or style_reference is not None:
                if asset.kind != "UPLOAD":
                    raise ToolPolicyError("重新设计主图需要当前会话中用户上传的商品原图")
                prompt = user_text[:1800]
            elif instruction:
                prompt += f" 用户补充：{instruction}"
            brief = normalize_direct_brief(
                {"instruction": prompt, "aspect_ratio": requested_aspect_ratio(user_text) or "1:1"},
                default_aspect_ratio="1:1",
            )
            if hero_type is not None:
                brief = add_hero_requirements(brief, hero_type, user_text)
            if style_reference is not None:
                brief = add_style_reference(brief, style_reference.id, user_text)
            if hero_type == "促销活动":
                try:
                    brief = replace(brief, promotion_layout=extract_promotion_layout(user_text))
                except ValueError as error:
                    raise ToolPolicyError(str(error)) from error
            generation = self.generation_service.enqueue(
                persisted_call.id, asset.id, compile_request_text(brief), brief.aspect_ratio,
                skill_version=skill_version, request_brief=brief.to_dict(),
            )
        elif name == "edit_previous_image":
            if style_reference is not None:
                raise ToolPolicyError("上传新商品图和参考图时，请直接描述要生成的新主图")
            source = resources["source_generation_id"]
            self._check_edit_source(session_id, source)
            try:
                if "requirement_set_id" in arguments:
                    requirement_set = resources["requirement_set_id"]
                    brief = resolve_requirement_selection(
                        requirement_set,
                        arguments,
                        session_id=session_id,
                        source_generation_id=source.id,
                        default_aspect_ratio=source.aspect_ratio,
                    )
                else:
                    brief = normalize_direct_brief(
                        arguments, default_aspect_ratio=source.aspect_ratio
                    )
                hero_type = hero_type_for_request(user_text, redesign=True)
                if hero_type is not None:
                    brief = add_hero_requirements(brief, hero_type, user_text)
                if source.request_brief is not None:
                    previous = request_brief_from_mapping(source.request_brief)
                    requirements = brief.required_changes
                    if previous.style_reference_asset_id:
                        reference_check = next(
                            item for item in previous.required_changes
                            if item.id == STYLE_REFERENCE_REQUIREMENT
                        )
                        requirements = tuple(item for item in requirements if item.id != HERO_LAYOUT)
                        requirements += (reference_check,)
                    if source.status == "FAILED":
                        inherited = "；".join(item.instruction for item in previous.required_changes
                                             if item.id != STYLE_REFERENCE_REQUIREMENT)
                        quality_report = self.repository.get_latest_quality_review(source.id)
                        repair = "；".join(item["repair_instruction"] for item in quality_report["defects"]) if quality_report else ""
                        requirements += (Requirement(
                            "previous-constraints", "OTHER", "沿用未更改的要求",
                            ("保留以下未被本轮修改覆盖的要求：" + inherited[:1100]
                             + ("。上一版修复建议：" + repair[:650] if repair else "")),
                            "保留未被本轮修改覆盖的要求，冲突时以本轮明确指令为准。",
                        ),)
                    brief = replace(
                        brief, required_changes=requirements,
                        style_reference_asset_id=previous.style_reference_asset_id,
                        promotion_layout=previous.promotion_layout,
                    )
                baseline = brief.promotion_layout
                if baseline is None and source.status == "FAILED":
                    original_call = self.repository.get_tool_call(source.tool_call_id)
                    original_message = self.repository.get_message(original_call.message_id)
                    if original_message.role == "USER" and hero_type_for_request(original_message.content) == "促销活动":
                        baseline = extract_promotion_layout(original_message.content)
                if hero_type != WHITE_HERO and (baseline is not None or hero_type == "促销活动"):
                    brief = replace(brief, promotion_layout=extract_promotion_layout(user_text, baseline))
                elif hero_type == WHITE_HERO:
                    brief = replace(brief, promotion_layout=None)
            except ValueError as error:
                raise ToolPolicyError(str(error)) from error
            generation = self.generation_service.enqueue(
                persisted_call.id,
                source.output_asset_id,
                compile_request_text(brief),
                brief.aspect_ratio,
                parent_generation_id=source.id,
                skill_version=skill_version,
                request_brief=brief.to_dict(),
            )
        elif name == "retry_generation":
            if style_reference is not None:
                raise ToolPolicyError("上传新商品图和参考图时，请直接描述要生成的新主图")
            source = resources["generation_id"]
            if source.status != "FAILED":
                raise ToolPolicyError("只能重试当前会话中的失败任务")
            generation = self.generation_service.retry(
                source.id, persisted_call.id, skill_version=skill_version
            )
        else:
            raise ToolPolicyError("未知工具")
        return {
            "generation_id": generation.id,
            "parent_generation_id": generation.parent_generation_id,
            "status": generation.status,
            "model": generation.model,
        }, generation

    def _owned_tool_resources(self, session_id: str, arguments: Mapping[str, Any]) -> Dict[str, Any]:
        lookups = {
            "asset_id": (self.repository.get_asset, "当前会话中没有这张素材，请重新上传商品图"),
            "generation_id": (self.repository.get_generation, "当前会话中没有这张生成图"),
            "requirement_set_id": (self.repository.get_edit_requirement_set, "当前会话中没有这组修改建议"),
        }
        resources = {}
        for field, resource_id in arguments.items():
            for suffix, (lookup, error_message) in lookups.items():
                if field == suffix or field.endswith("_" + suffix):
                    try:
                        resource = lookup(resource_id)
                    except KeyError:
                        raise ToolPolicyError(error_message) from None
                    owner = resource["session_id"] if isinstance(resource, Mapping) else resource.session_id
                    if owner != session_id:
                        raise ToolPolicyError(error_message)
                    resources[field] = resource
                    break
        return resources

    def _check_edit_source(self, session_id: str, source: GenerationView) -> None:
        if source.status not in {"COMPLETED", "FAILED"} or not source.output_asset_id:
            raise ToolPolicyError("只能修改当前会话中已有候选图的任务")
        self._owned_tool_resources(session_id, {"output_asset_id": source.output_asset_id})

    def _validate_generation_target(self, session_id: str, target: GenerationTarget) -> None:
        action, generation_id = target
        source = self._owned_tool_resources(session_id, {"generation_id": generation_id})["generation_id"]
        if action == "edit":
            self._check_edit_source(session_id, source)
        elif source.status != "FAILED":
            raise ValueError("只能重试当前会话中的失败任务。")

    @staticmethod
    def _visible_text(text: str, target: Optional[GenerationTarget]) -> str:
        return text.replace(target[1], "所选任务") if target else text

    def _restore_turn(self, user_message: MessageView) -> AgentTurnResult:
        messages = self.repository.list_messages(user_message.session_id)
        assistant = None
        found = False
        for message in messages:
            if message.id == user_message.id:
                found = True
                continue
            if found and message.role == "ASSISTANT":
                assistant = message
                break
        if assistant is None:
            assistant = self.repository.create_message(
                user_message.session_id, "ASSISTANT", "原请求已保存，请刷新查看状态。",
                skill_version=user_message.skill_version,
            )
        calls = tuple(
            call for call in self.repository.list_tool_calls(user_message.session_id)
            if call.message_id == user_message.id
        )
        call_ids = {call.id for call in calls}
        generation = next(
            (
                item for item in self.repository.list_generations(user_message.session_id)
                if item.tool_call_id in call_ids
            ),
            None,
        )
        return AgentTurnResult(user_message, assistant, calls, generation)

    def _reject_plan(
        self,
        user_message: MessageView,
        provider_call: AgentToolCall,
        reason: str,
        *,
        previous_calls: Tuple[ToolCallView, ...] = (),
        generation: Optional[GenerationView] = None,
    ) -> AgentTurnResult:
        persisted = self.repository.create_tool_call(
            user_message.session_id,
            user_message.id,
            provider_call.name or "INVALID_TOOL",
            provider_call.arguments if isinstance(provider_call.arguments, dict) else {},
        )
        rejected = self.repository.complete_tool_call(
            persisted.id, {"error": "POLICY_REJECTED"}, status="REJECTED"
        )
        assistant = self.repository.create_message(
            user_message.session_id, "ASSISTANT", f"本轮工具调用已拒绝：{self._safe_reason(reason)}。",
            skill_version=user_message.skill_version,
        )
        return AgentTurnResult(
            user_message,
            assistant,
            previous_calls + (rejected,),
            generation,
        )

    def _provider_failure(
        self, user_message: MessageView, error: ProviderError
    ) -> AgentTurnResult:
        code = "".join(
            character for character in str(error.code)
            if character.isalnum() or character in "-_"
        )[:40] or "PROVIDER_ERROR"
        request_id = "".join(
            character for character in str(error.request_id or "")
            if character.isalnum() or character in "-_"
        )[:100]
        summaries = {
            "AUTHENTICATION": "火山方舟鉴权失败，请检查 API Key 是否有效且已生效。",
            "PERMISSION": "火山方舟权限不足，请检查 API Key 所属项目、资源权限与 IP 白名单。",
            "BALANCE": "火山方舟余额或配额不足，请检查账户用量。",
            "RATE_LIMIT": "火山方舟当前限流，请稍后由你手动重试。",
            "UNCONFIGURED": "火山方舟尚未完成配置。",
        }
        details = f"错误码：{code}"
        if request_id:
            details += f"；请求 ID：{request_id}"
        assistant = self.repository.create_message(
            user_message.session_id,
            "ASSISTANT",
            f"{summaries.get(code, '智能体暂时无法连接火山方舟。')}"
            f"（{details}）本轮没有创建任何付费图片任务。",
            skill_version=user_message.skill_version,
        )
        return AgentTurnResult(user_message, assistant)

    def _active_skill(self) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        if self.learning_service is None:
            return None, None
        try:
            skill = self.learning_service.active_skill()
            return skill, str(skill.get("version")) if skill.get("version") else None
        except Exception:
            return None, None

    def _process_learning(self, result: AgentTurnResult) -> None:
        if self.learning_service is None:
            return
        try:
            self.learning_service.process_turn(result)
        except Exception:
            pass

    @staticmethod
    def _safe_reason(error: Any) -> str:
        reason = str(error)
        return reason[:120].replace("\\", "/")
