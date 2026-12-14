import io
import tempfile
import time
import unittest
from pathlib import Path

from PIL import Image

from app.agent.orchestrator import AgentOrchestrator
from app.agent.tools import FREE_TOOLS, ToolPolicyError, validate_tool_arguments
from app.config import Settings
from app.database import Database
from app.generations import GenerationService, GenerationWorker
from app.learning.service import LearningService
from app.media import MediaStore
from app.prompt_policy import ImagePromptPolicy
from app.providers.base import (
    AgentCompletion,
    AgentToolCall,
    GeneratedImage,
    ProviderError,
)
from app.repositories import AgentRepository
from app.quality import TestImageQualityReviewer


def png_bytes(color=(180, 100, 40)):
    stream = io.BytesIO()
    Image.new("RGB", (8, 8), color).save(stream, "PNG")
    return stream.getvalue()


class ScriptedAgent:
    def __init__(self, *steps):
        self.steps = list(steps)
        self.requests = []

    def complete(self, request):
        self.requests.append(request)
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


class InstantImageProvider:
    def __init__(self):
        self.requests = []

    def generate(self, request):
        self.requests.append(request)
        return GeneratedImage(png_bytes(), "image/png", f"image-{len(self.requests)}")


class RecordingLearningService:
    def __init__(self, fail=False):
        self.turns = []
        self.fail = fail

    def active_skill(self):
        return {"version": "1.2.3", "prompt_overlays": ["保持瓶身文字"], "default_aspect_ratio": "3:4", "route_defaults": {}}

    def process_turn(self, turn):
        self.turns.append(turn)
        if self.fail:
            raise RuntimeError("learning must not break the turn")


def call(name, arguments, call_id="call-1"):
    return AgentToolCall(id=call_id, name=name, arguments=arguments)


class AgentOrchestratorTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.settings = Settings(
            project_root=self.root,
            api_key="secret-value",
            agent_model="agent",
            image_model="image",
            data_dir=self.root / ".data",
            database_path=self.root / ".data" / "agent.sqlite3",
        )
        self.database = Database(self.settings.database_path)
        self.database.initialize()
        self.repo = AgentRepository(self.database)
        self.media = MediaStore(self.settings, self.repo)
        self.session = self.repo.create_session("智能体")
        self.upload = self.media.save_upload(
            self.session.id, "product.png", "image/png", io.BytesIO(png_bytes())
        )
        self.image_provider = InstantImageProvider()
        self.worker = GenerationWorker(
            self.repo,
            self.media,
            self.image_provider,
            TestImageQualityReviewer(),
            ImagePromptPolicy(self.repo),
            LearningService(self.repo),
        )
        self.worker.start()
        self.generation_service = GenerationService(self.repo, self.worker, self.settings.image_model)

    def tearDown(self):
        self.worker.shutdown()
        self.temp_dir.cleanup()

    def orchestrator(self, agent, learning_service=None):
        return AgentOrchestrator(
            settings=self.settings,
            repository=self.repo,
            media_store=self.media,
            generation_service=self.generation_service,
            agent_provider=agent,
            learning_service=learning_service,
        )

    def wait_completed(self, generation_id):
        deadline = time.time() + 2
        while time.time() < deadline:
            generation = self.repo.get_generation(generation_id)
            if generation.status in ("COMPLETED", "FAILED"):
                return generation
            time.sleep(0.01)
        self.fail("generation did not finish")

    def test_clarification_persists_messages_without_tool_or_generation(self):
        agent = ScriptedAgent(AgentCompletion("请告诉我希望的画面比例。"))

        result = self.orchestrator(agent).submit_message(
            self.session.id, "帮我做商品图", "request-clarify", self.upload
        )

        self.assertEqual(result.assistant_message.content, "请告诉我希望的画面比例。")
        self.assertEqual(result.tool_calls, ())
        self.assertIsNone(result.generation)
        self.assertEqual(len(agent.requests), 1)
        self.assertEqual(agent.requests[0].messages[-1].images[0].media_type, "image/png")

    def test_active_skill_is_injected_versioned_and_learning_failure_is_isolated(self):
        learning = RecordingLearningService(fail=True)
        agent = ScriptedAgent(AgentCompletion(
            "已理解你的偏好。",
            learning_observations=({"type": "memory", "source_type": "EXPLICIT", "key": "ratio", "value": "3:4"},),
        ))

        result = self.orchestrator(agent, learning).submit_message(
            self.session.id, "以后都用三比四", "request-learning"
        )

        self.assertIn("1.2.3", agent.requests[0].messages[0].content)
        self.assertIn("保持瓶身文字", agent.requests[0].messages[0].content)
        self.assertEqual(result.user_message.skill_version, "1.2.3")
        self.assertEqual(result.assistant_message.skill_version, "1.2.3")
        self.assertEqual(len(learning.turns), 1)
        self.assertEqual(result.assistant_message.content, "已理解你的偏好。")

    def test_legal_generation_executes_one_paid_tool_and_returns_final_reply(self):
        agent = ScriptedAgent(
            AgentCompletion(
                "",
                (
                    call(
                        "generate_product_image",
                        {
                            "input_asset_id": self.upload.id,
                            "prompt": "暖色浴室香氛商品图",
                            "aspect_ratio": "3:4",
                        },
                    ),
                ),
                provider_request_id="agent-plan",
            ),
            AgentCompletion("已开始生成，完成后会显示在这里。", provider_request_id="agent-final"),
        )

        result = self.orchestrator(agent).submit_message(
            self.session.id, "做一张暖色浴室场景图", "request-generate", self.upload
        )

        self.assertEqual(result.generation.status, "QUEUED")
        self.assertEqual(result.tool_calls[0].status, "COMPLETED")
        self.assertEqual(result.assistant_message.content, "已开始生成，完成后会显示在这里。")
        self.assertEqual(len(agent.requests), 2)
        self.assertEqual(agent.requests[1].messages[-1].role, "tool")
        self.assertEqual(self.wait_completed(result.generation.id).status, "COMPLETED")

    def test_generation_job_records_the_active_skill_version(self):
        learning = RecordingLearningService()
        agent = ScriptedAgent(
            AgentCompletion("", (call("generate_product_image", {
                "input_asset_id": self.upload.id,
                "prompt": "保持包装的商品图",
                "aspect_ratio": "3:4",
            }),)),
            AgentCompletion("已创建任务。"),
        )

        result = self.orchestrator(agent, learning).submit_message(
            self.session.id, "做商品图", "request-versioned-generation", self.upload
        )

        self.assertEqual(result.generation.skill_version, "1.2.3")

    def test_white_background_adds_non_overridable_business_constraints(self):
        agent = ScriptedAgent(
            AgentCompletion(
                "",
                (
                    call(
                        "create_white_background",
                        {"input_asset_id": self.upload.id, "instruction": "柔和阴影"},
                    ),
                ),
            ),
            AgentCompletion("正在制作白底图。"),
        )

        result = self.orchestrator(agent).submit_message(
            self.session.id, "做白底主图", "request-white", self.upload
        )

        prompt = self.repo.get_generation(result.generation.id).prompt
        self.assertIn("纯白背景", prompt)
        self.assertIn("保留商品结构与包装信息", prompt)
        self.assertIn("自然接触阴影", prompt)
        self.assertIn("柔和阴影", prompt)

    def test_history_is_a_free_tool_and_does_not_generate(self):
        agent = ScriptedAgent(
            AgentCompletion("", (call("list_generation_history", {"limit": 10}),)),
            AgentCompletion("当前还没有生成记录。"),
        )

        result = self.orchestrator(agent).submit_message(
            self.session.id, "我之前生成了什么", "request-history"
        )

        self.assertIsNone(result.generation)
        self.assertEqual(len(result.tool_calls), 1)
        self.assertEqual(len(self.image_provider.requests), 0)

    def test_history_lookup_can_be_followed_by_one_paid_edit_and_final_reply(self):
        completed = self._stored_generation("COMPLETED", with_output=True)
        agent = ScriptedAgent(
            AgentCompletion(
                "",
                (call("list_generation_history", {"limit": 1}, "history-1"),),
            ),
            AgentCompletion(
                "",
                (
                    call(
                        "edit_previous_image",
                        {
                            "source_generation_id": completed.id,
                            "instruction": "提升质感、调整场景、优化构图并修正细节",
                        },
                        "edit-1",
                    ),
                ),
            ),
            AgentCompletion("已按四项建议创建修改任务。"),
        )

        result = self.orchestrator(agent).submit_message(
            self.session.id, "4点都要", "request-history-then-edit"
        )

        self.assertIsNotNone(result.generation)
        self.assertEqual(result.generation.parent_generation_id, completed.id)
        self.assertEqual(
            [item.tool_name for item in result.tool_calls],
            ["list_generation_history", "edit_previous_image"],
        )
        self.assertTrue(all(item.status == "COMPLETED" for item in result.tool_calls))
        self.assertEqual(result.assistant_message.content, "已按四项建议创建修改任务。")
        self.assertEqual(len(agent.requests), 3)
        self.assertEqual(self.wait_completed(result.generation.id).quality_status, "PASSED")
        self.assertEqual(len(self.image_provider.requests), 1)

    def test_proposed_four_requirements_select_all_persists_exact_brief(self):
        completed = self._stored_generation("COMPLETED", with_output=True)
        requirements = [
            {
                "category": category,
                "label": label,
                "instruction": instruction,
                "acceptance_criteria": acceptance,
            }
            for category, label, instruction, acceptance in (
                ("TEXTURE_DETAIL", "提升质感", "增强蕾丝和缝线细节", "细节清晰且商品结构不变"),
                ("SCENE_COLOR", "调整色调", "改为冷色背景", "背景呈现冷色且商品颜色不变"),
                ("COMPOSITION_LAYOUT", "优化构图", "商品居中并预留文案区", "商品居中且右上方有留白"),
                ("DETAIL_CLEANUP", "清理瑕疵", "去除手部和多余杂物", "画面无肢体和干扰杂物"),
            )
        ]
        proposer = ScriptedAgent(
            AgentCompletion("", (call("propose_edit_requirements", {
                "source_generation_id": completed.id,
                "requirements": requirements,
            }, "propose-1"),)),
            AgentCompletion("我已列出 4 项可选修改。"),
        )
        proposed = self.orchestrator(proposer).submit_message(
            self.session.id, "请给出修改建议", "request-propose-four"
        )
        requirement_set_id = proposed.tool_calls[0].result["requirement_set_id"]

        selector = ScriptedAgent(
            AgentCompletion("", (call("edit_previous_image", {
                "source_generation_id": completed.id,
                "requirement_set_id": requirement_set_id,
                "select_all": True,
            }, "select-all-1"),)),
            AgentCompletion("已按 4 项建议创建修改任务。"),
        )
        selected = self.orchestrator(selector).submit_message(
            self.session.id, "4点都要", "request-select-all-four"
        )
        stored = self.repo.get_generation(selected.generation.id)

        self.assertEqual(requirement_set_id, proposed.tool_calls[0].result["requirement_set_id"])
        self.assertEqual(
            [item["id"] for item in stored.request_brief["required_changes"]],
            ["req-1", "req-2", "req-3", "req-4"],
        )
        self.assertEqual(
            [item["category"] for item in stored.request_brief["required_changes"]],
            ["TEXTURE_DETAIL", "SCENE_COLOR", "COMPOSITION_LAYOUT", "DETAIL_CLEANUP"],
        )
        self.assertEqual(self.wait_completed(selected.generation.id).quality_status, "PASSED")
        self.assertEqual(len(self.image_provider.requests), 1)

    def test_direct_structured_requirements_are_persisted(self):
        agent = ScriptedAgent(
            AgentCompletion("", (call("generate_product_image", {
                "input_asset_id": self.upload.id,
                "requirements": [{
                    "category": "SCENE_COLOR",
                    "label": "冷色场景",
                    "instruction": "改为冷色科技背景",
                    "acceptance_criteria": "背景为冷色且商品颜色不变",
                }],
                "aspect_ratio": "3:4",
            }, "direct-1"),)),
            AgentCompletion("已创建任务。"),
        )

        result = self.orchestrator(agent).submit_message(
            self.session.id, "做冷色科技商品图", "request-direct-structured", self.upload
        )

        stored = self.repo.get_generation(result.generation.id)
        self.assertEqual(stored.request_brief["required_changes"][0]["category"], "SCENE_COLOR")
        self.assertIn("商品版型", stored.request_brief["preserve_rules"][0])
        self.assertIn("不得添加水印", stored.request_brief["forbidden_changes"][0])

    def test_generation_prefers_structured_requirements_over_redundant_prompt(self):
        agent = ScriptedAgent(
            AgentCompletion("", (call("generate_product_image", {
                "input_asset_id": self.upload.id,
                "prompt": "淘宝风格商品主图，商品居中突出",
                "requirements": [{
                    "category": "COMPOSITION_LAYOUT",
                    "label": "淘宝主图构图",
                    "instruction": "商品完整展示在画面中心",
                    "acceptance_criteria": "商品完整无裁切且居中",
                }],
                "aspect_ratio": "1:1",
            }, "structured-with-prompt"),)),
            AgentCompletion("已按逐项要求创建任务。"),
        )

        result = self.orchestrator(agent).submit_message(
            self.session.id, "根据淘宝的风格生成商品主图", "request-redundant-prompt", self.upload
        )

        self.assertIsNotNone(result.generation)
        self.assertEqual(result.tool_calls[0].status, "COMPLETED")
        self.assertNotIn("prompt", result.tool_calls[0].arguments)
        stored = self.repo.get_generation(result.generation.id)
        self.assertEqual(
            stored.request_brief["required_changes"][0]["label"], "淘宝主图构图"
        )
        self.assertNotIn("淘宝风格商品主图，商品居中突出", stored.prompt)

    def test_generic_taobao_main_image_does_not_default_to_plain_white(self):
        agent = ScriptedAgent(
            AgentCompletion("", (call("create_white_background", {
                "input_asset_id": self.upload.id, "instruction": "商品居中，纯白背景",
            }),)),
            AgentCompletion("任务已创建。"),
        )
        result = self.orchestrator(agent).submit_message(
            self.session.id, "按照淘宝的风格来，生成电商主图页", "taobao-hero", self.upload
        )
        self.assertIsNotNone(result.generation)
        stored = self.repo.get_generation(result.generation.id)
        checks = {item["id"]: item for item in stored.request_brief["required_changes"]}
        self.assertEqual(checks["hero-layout"]["label"], "主图类型 · 细节特写")
        self.assertIn("至少两项", checks["hero-layout"]["acceptance_criteria"])
        self.assertIn("用户原话", checks["hero-claims"]["instruction"])
        self.assertNotIn("纯白背景", stored.prompt)

    def test_uploaded_product_supersedes_a_planner_asset_id_that_does_not_exist(self):
        agent = ScriptedAgent(
            AgentCompletion("", (call("generate_product_image", {
                "input_asset_id": "661e1d890b3a6e4a33187213819d1e19",
                "prompt": "红金促销主图", "aspect_ratio": "1:1",
            }),)),
            AgentCompletion("任务已创建。"),
        )
        result = self.orchestrator(agent).submit_message(
            self.session.id, "生成红金促销主图", "bind-product-upload", self.upload
        )
        self.assertIsNotNone(result.generation)
        self.assertEqual(result.generation.source_asset_id, self.upload.id)
        self.assertEqual(result.tool_calls[0].arguments["input_asset_id"], self.upload.id)

    def test_explicit_benefit_hero_preserves_claim_basis_in_brief(self):
        agent = ScriptedAgent(
            AgentCompletion("", (call("generate_product_image", {
                "input_asset_id": self.upload.id, "aspect_ratio": "1:1", "prompt": "突出泵头",
            }),)),
            AgentCompletion("任务已创建。"),
        )
        result = self.orchestrator(agent).submit_message(
            self.session.id, "做一张功效卖点主图，原包装卖点是细腻绵密", "benefit-hero", self.upload
        )
        self.assertIsNotNone(result.generation)
        stored = self.repo.get_generation(result.generation.id)
        checks = {item["id"]: item for item in stored.request_brief["required_changes"]}
        self.assertEqual(checks["hero-layout"]["label"], "主图类型 · 功效卖点")
        self.assertIn("细腻绵密", checks["hero-claims"]["instruction"])
        self.assertIn("未经证实", checks["hero-claims"]["acceptance_criteria"])

    def test_requirement_set_cannot_cross_session_or_source_generation(self):
        source = self._stored_generation("COMPLETED", with_output=True)
        other_source = self._stored_generation("COMPLETED", with_output=True)
        requirement_set = self.repo.create_edit_requirement_set(
            self.session.id,
            source.id,
            [{
                "id": "req-1",
                "category": "OTHER",
                "label": "保持商品",
                "instruction": "调整背景",
                "acceptance_criteria": "背景改变且商品不变",
            }],
        )
        mismatched = ScriptedAgent(AgentCompletion("", (call("edit_previous_image", {
            "source_generation_id": other_source.id,
            "requirement_set_id": requirement_set["id"],
            "select_all": True,
        }),)))
        result = self.orchestrator(mismatched).submit_message(
            self.session.id, "错配建议集", "request-mismatched-set"
        )
        self.assertIsNone(result.generation)
        self.assertIn("拒绝", result.assistant_message.content)

        other_session = self.repo.create_session("其他会话")
        other_message = self.repo.create_message(other_session.id, "ASSISTANT", "历史")
        other_upload = self.media.save_upload(
            other_session.id, "other.png", "image/png", io.BytesIO(png_bytes())
        )
        other_tool = self.repo.create_tool_call(
            other_session.id, other_message.id, "generate_product_image", {"prompt": "历史"}
        )
        foreign_generation = self.repo.create_generation(
            other_session.id, other_tool.id, other_upload.id, prompt="历史",
            model="image", aspect_ratio="1:1", size="2048x2048", output_format="png",
            status="COMPLETED",
        )
        foreign_set = self.repo.create_edit_requirement_set(
            other_session.id, foreign_generation.id, requirement_set["requirements"]
        )
        cross = ScriptedAgent(AgentCompletion("", (call("edit_previous_image", {
            "source_generation_id": source.id,
            "requirement_set_id": foreign_set["id"],
            "select_all": True,
        }),)))
        cross_result = self.orchestrator(cross).submit_message(
            self.session.id, "跨会话建议集", "request-cross-session-set"
        )
        self.assertIsNone(cross_result.generation)
        self.assertIn("拒绝", cross_result.assistant_message.content)

    def test_proposal_requires_the_candidate_asset_to_belong_to_the_generation_session(self):
        source = self._stored_generation("COMPLETED", with_output=True)
        other = self.repo.create_session("另一个会话")
        foreign_asset = self.media.save_generated(other.id, png_bytes(), "image/png")
        self.repo.update_generation(source.id, output_asset_id=foreign_asset.id)
        agent = ScriptedAgent(AgentCompletion("", (call("propose_edit_requirements", {
            "source_generation_id": source.id,
            "requirements": [{"category": "OTHER", "label": "背景", "instruction": "更换背景",
                              "acceptance_criteria": "保留商品"}],
        }),)), AgentCompletion("建议已保存。"))

        result = self.orchestrator(agent).submit_message(self.session.id, "列出修改建议", "invalid-candidate")

        self.assertEqual(result.tool_calls[0].status, "REJECTED")
        self.assertIn("当前会话", result.assistant_message.content)
        self.assertEqual(self.image_provider.requests, [])

    def test_tool_loop_stops_after_two_controlled_rounds(self):
        agent = ScriptedAgent(
            AgentCompletion("", (call("list_generation_history", {"limit": 1}, "free-1"),)),
            AgentCompletion("", (call("list_generation_history", {"limit": 1}, "free-2"),)),
            AgentCompletion("", (call("list_generation_history", {"limit": 1}, "free-3"),)),
        )

        result = self.orchestrator(agent).submit_message(
            self.session.id, "连续查询", "request-two-tool-round-limit"
        )

        self.assertEqual(len(result.tool_calls), 2)
        self.assertEqual(len(agent.requests), 3)
        self.assertIn("停止", result.assistant_message.content)
        self.assertIsNone(result.generation)
        self.assertEqual(len(self.image_provider.requests), 0)

    def test_paid_tool_limit_remains_cumulative_across_rounds(self):
        completed = self._stored_generation("COMPLETED", with_output=True)
        agent = ScriptedAgent(
            AgentCompletion(
                "",
                (
                    call(
                        "edit_previous_image",
                        {"source_generation_id": completed.id, "instruction": "第一次修改"},
                        "paid-round-1",
                    ),
                ),
            ),
            AgentCompletion(
                "",
                (
                    call(
                        "edit_previous_image",
                        {"source_generation_id": completed.id, "instruction": "第二次修改"},
                        "paid-round-2",
                    ),
                ),
            ),
        )

        result = self.orchestrator(agent).submit_message(
            self.session.id, "连续修改两次", "request-cumulative-paid-limit"
        )

        self.assertIsNotNone(result.generation)
        self.assertEqual(result.generation.parent_generation_id, completed.id)
        self.assertIn("拒绝", result.assistant_message.content)
        self.assertEqual(self.wait_completed(result.generation.id).quality_status, "PASSED")
        self.assertEqual(len(self.image_provider.requests), 1)
        self.assertEqual(len(self.repo.list_generations(self.session.id)), 2)

    def test_defect_report_schema_accepts_only_allowlisted_bounded_feedback(self):
        arguments = {
            "generation_id": "generation-1",
            "defect_code": "HAND_ANATOMY",
            "description": "两根手指粘住了",
        }
        self.assertEqual(
            validate_tool_arguments("report_generation_defect", arguments), arguments
        )
        self.assertIn("report_generation_defect", FREE_TOOLS)
        for invalid in (
            {**arguments, "extra": True},
            {**arguments, "defect_code": "BUDGET_OVERRIDE"},
            {**arguments, "description": ""},
            {**arguments, "description": "x" * 501},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ToolPolicyError):
                validate_tool_arguments("report_generation_defect", invalid)

    def test_reports_defect_and_executes_one_paid_edit_in_same_turn(self):
        completed = self._stored_generation("COMPLETED", with_output=True)
        learning = LearningService(self.repo)
        agent = ScriptedAgent(
            AgentCompletion(
                "",
                (
                    call(
                        "report_generation_defect",
                        {
                            "generation_id": completed.id,
                            "defect_code": "HAND_ANATOMY",
                            "description": "两根手指粘住了",
                        },
                        "report-1",
                    ),
                    call(
                        "edit_previous_image",
                        {
                            "source_generation_id": completed.id,
                            "instruction": "只修复手部为五根清晰分离的自然手指",
                        },
                        "edit-1",
                    ),
                ),
            ),
            AgentCompletion("已记录手部错误并开始受控修复。"),
        )

        result = self.orchestrator(agent, learning).submit_message(
            self.session.id,
            f"图片 {completed.id} 的两个手指粘住了，请修复",
            "request-report-and-edit",
        )

        self.assertEqual([item.tool_name for item in result.tool_calls], [
            "report_generation_defect", "edit_previous_image"
        ])
        self.assertTrue(result.tool_calls[0].result["recorded"])
        self.assertEqual(result.tool_calls[0].result["defect_code"], "HAND_ANATOMY")
        self.assertEqual(result.generation.parent_generation_id, completed.id)
        memory = next(item for item in learning.list_memories() if item["key"] == "HAND_ANATOMY")
        self.assertEqual(memory["value"]["lastEvidence"], "两根手指粘住了")

    def test_defect_report_rejects_cross_session_and_does_not_expand_paid_limit(self):
        other_session = self.repo.create_session("其他会话")
        other_message = self.repo.create_message(other_session.id, "ASSISTANT", "历史")
        other_asset = self.media.save_upload(
            other_session.id, "other.png", "image/png", io.BytesIO(png_bytes())
        )
        other_tool = self.repo.create_tool_call(
            other_session.id, other_message.id, "generate_product_image", {"prompt": "其他"}
        )
        other_generation = self.repo.create_generation(
            other_session.id, other_tool.id, other_asset.id, prompt="其他", model="image",
            aspect_ratio="1:1", size="2048x2048", output_format="png", status="COMPLETED",
        )
        cross_agent = ScriptedAgent(AgentCompletion("", (call(
            "report_generation_defect",
            {
                "generation_id": other_generation.id,
                "defect_code": "HAND_ANATOMY",
                "description": "跨会话错误",
            },
        ),)))
        cross = self.orchestrator(cross_agent, LearningService(self.repo)).submit_message(
            self.session.id, "记录别的会话", "request-cross-report"
        )
        self.assertIn("拒绝", cross.assistant_message.content)

        completed = self._stored_generation("COMPLETED", with_output=True)
        too_many_paid = ScriptedAgent(AgentCompletion(
            "",
            (
                call("report_generation_defect", {
                    "generation_id": completed.id,
                    "defect_code": "HAND_ANATOMY",
                    "description": "手指错误",
                }, "report-limit"),
                call("edit_previous_image", {
                    "source_generation_id": completed.id,
                    "instruction": "修手",
                }, "edit-limit-1"),
                call("edit_previous_image", {
                    "source_generation_id": completed.id,
                    "instruction": "再修一次",
                }, "edit-limit-2"),
            ),
        ))
        rejected = self.orchestrator(
            too_many_paid, LearningService(self.repo)
        ).submit_message(self.session.id, "执行两次修改", "request-paid-limit-with-report")
        self.assertIn("拒绝", rejected.assistant_message.content)
        self.assertIsNone(rejected.generation)

    def test_edit_previous_result_and_retry_failed_job_build_version_chains(self):
        completed = self._stored_generation("COMPLETED", with_output=True)
        edit_agent = ScriptedAgent(
            AgentCompletion(
                "",
                (
                    call(
                        "edit_previous_image",
                        {
                            "source_generation_id": completed.id,
                            "instruction": "背景换成冷色科技风",
                        },
                    ),
                ),
            ),
            AgentCompletion("正在修改上一张结果。"),
        )
        edited = self.orchestrator(edit_agent).submit_message(
            self.session.id, "改成科技风", "request-edit"
        )
        self.assertEqual(edited.generation.parent_generation_id, completed.id)
        self.assertEqual(
            edited.generation.source_asset_id, self.repo.get_generation(completed.id).output_asset_id
        )

        failed = self._stored_generation("FAILED")
        retry_agent = ScriptedAgent(
            AgentCompletion("", (call("retry_generation", {"generation_id": failed.id}),)),
            AgentCompletion("已按你的要求重试。"),
        )
        retried = self.orchestrator(retry_agent).submit_message(
            self.session.id, "重试失败任务", "request-retry"
        )
        self.assertEqual(retried.generation.parent_generation_id, failed.id)

    def test_duplicate_client_request_returns_original_turn_without_provider_call(self):
        agent = ScriptedAgent(AgentCompletion("需要更多信息。"))
        orchestrator = self.orchestrator(agent)
        first = orchestrator.submit_message(
            self.session.id, "先问一下", "same-request", self.upload
        )
        second = orchestrator.submit_message(
            self.session.id, "重复发送", "same-request", self.upload
        )

        self.assertEqual(second.user_message.id, first.user_message.id)
        self.assertEqual(second.assistant_message.id, first.assistant_message.id)
        self.assertEqual(len(agent.requests), 1)

    def test_edits_failed_candidate_with_original_style_and_idempotent_request(self):
        from app.hero_images import add_style_reference
        from app.request_briefs import normalize_direct_brief

        reference = self.media.save_upload(
            self.session.id, "style.png", "image/png", io.BytesIO(png_bytes((20, 30, 40)))
        )
        brief = add_style_reference(
            normalize_direct_brief({"instruction": "保留红金背景和完整包装"}, default_aspect_ratio="3:4"),
            reference.id, "红金背景",
        )
        message = self.repo.create_message(self.session.id, "USER", "历史任务")
        tool = self.repo.create_tool_call(self.session.id, message.id, "generate_product_image", {})
        source = self.repo.create_generation(
            self.session.id, tool.id, self.upload.id, prompt="历史",
            model="image", aspect_ratio="3:4", size="1728x2304", output_format="png",
            status="FAILED", request_brief=brief.to_dict(),
        )
        candidate = self.media.save_generated(self.session.id, png_bytes((20, 220, 100)), "image/png")
        self.repo.update_generation(source.id, output_asset_id=candidate.id, quality_status="FAILED")
        agent = ScriptedAgent(
            AgentCompletion("", (call("edit_previous_image", {
                "source_generation_id": source.id, "instruction": "放大商品",
            }),)),
            AgentCompletion("已提交修改。"),
        )
        orchestrator = self.orchestrator(agent)
        updated = orchestrator.submit_message(self.session.id, "放大商品", "edit-candidate")
        duplicate = orchestrator.submit_message(self.session.id, "放大商品", "edit-candidate")
        self.assertIsNotNone(updated.generation, updated.assistant_message.content)
        self.assertEqual(duplicate.generation.id, updated.generation.id)
        self.assertEqual(updated.generation.parent_generation_id, source.id)
        self.assertEqual(updated.generation.source_asset_id, candidate.id)
        self.assertEqual(updated.generation.request_brief["style_reference_asset_id"], reference.id)
        self.assertIn("保留红金背景和完整包装", updated.generation.prompt)
        self.assertEqual(updated.generation.aspect_ratio, "3:4")
        self.assertEqual(self.wait_completed(updated.generation.id).quality_status, "PASSED")
        self.assertEqual(len(self.image_provider.requests), 1)

    def test_policy_rejects_unknown_extra_invalid_cross_session_and_tool_limits(self):
        other_session = self.repo.create_session("其他")
        other_asset = self.media.save_upload(
            other_session.id, "other.png", "image/png", io.BytesIO(png_bytes())
        )
        invalid_calls = (
            call("unknown_tool", {}),
            call(
                "generate_product_image",
                {
                    "input_asset_id": self.upload.id,
                    "prompt": "x",
                    "aspect_ratio": "1:1",
                    "extra": True,
                },
            ),
            call(
                "generate_product_image",
                {"input_asset_id": self.upload.id, "prompt": "x", "aspect_ratio": "2:3"},
            ),
            call(
                "generate_product_image",
                {"input_asset_id": other_asset.id, "prompt": "x", "aspect_ratio": "1:1"},
            ),
        )
        for index, invalid in enumerate(invalid_calls):
            with self.subTest(tool=invalid.name, index=index):
                agent = ScriptedAgent(AgentCompletion("", (invalid,)))
                result = self.orchestrator(agent).submit_message(
                    self.session.id, "非法", f"invalid-{index}"
                )
                self.assertIsNone(result.generation)
                self.assertIn("拒绝", result.assistant_message.content)
                stored = [
                    item for item in self.repo.list_tool_calls(self.session.id)
                    if item.message_id == result.user_message.id
                ]
                self.assertEqual(len(stored), 1)

        paid_twice = ScriptedAgent(
            AgentCompletion(
                "",
                (
                    call(
                        "generate_product_image",
                        {"input_asset_id": self.upload.id, "prompt": "a", "aspect_ratio": "1:1"},
                        "paid-1",
                    ),
                    call(
                        "create_white_background",
                        {"input_asset_id": self.upload.id, "instruction": None},
                        "paid-2",
                    ),
                ),
            )
        )
        result = self.orchestrator(paid_twice).submit_message(
            self.session.id, "两次", "invalid-paid"
        )
        self.assertIsNone(result.generation)
        self.assertIn("拒绝", result.assistant_message.content)

        four_free = ScriptedAgent(
            AgentCompletion(
                "",
                tuple(call("list_generation_history", {"limit": 1}, f"free-{i}") for i in range(4)),
            )
        )
        result = self.orchestrator(four_free).submit_message(
            self.session.id, "太多查询", "invalid-free"
        )
        self.assertIsNone(result.generation)
        self.assertIn("拒绝", result.assistant_message.content)

    def test_provider_error_never_leaks_secret_or_absolute_path(self):
        agent = ScriptedAgent(
            ProviderError(
                "PERMISSION",
                "secret-value at C:\\Users\\name\\private.txt",
                "request-x",
            )
        )

        result = self.orchestrator(agent).submit_message(
            self.session.id, "测试错误", "request-error"
        )

        self.assertNotIn("secret-value", result.assistant_message.content)
        self.assertNotIn("C:\\Users", result.assistant_message.content)
        self.assertIn("权限", result.assistant_message.content)
        self.assertIn("PERMISSION", result.assistant_message.content)
        self.assertIn("request-x", result.assistant_message.content)
        self.assertIsNone(result.generation)

    def _stored_generation(self, status, with_output=False):
        message = self.repo.create_message(self.session.id, "ASSISTANT", "历史任务")
        tool = self.repo.create_tool_call(
            self.session.id, message.id, "generate_product_image", {"prompt": "历史"}
        )
        generation = self.repo.create_generation(
            self.session.id,
            tool.id,
            self.upload.id,
            prompt="历史图",
            model=self.settings.image_model,
            aspect_ratio="1:1",
            size="2048x2048",
            output_format="png",
            status=status,
        )
        changes = {}
        if with_output:
            output = self.media.save_generated(self.session.id, png_bytes((20, 220, 100)), "image/png")
            changes["output_asset_id"] = output.id
        if status == "FAILED":
            changes.update(error_code="TEST", error_message="失败")
        if changes:
            generation = self.repo.update_generation(generation.id, **changes)
        return generation


if __name__ == "__main__":
    unittest.main()
