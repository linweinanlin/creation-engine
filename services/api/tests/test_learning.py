import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from app.database import Database
from app.learning.evaluator import SkillEvaluator
from app.learning.policy import EvolutionPolicy
from app.learning.service import LearningService
from app.prompt_policy import DEFECT_GUIDANCE, REQUIREMENT_GUIDANCE, ImagePromptPolicy
from app.quality import (
    ALLOWED_DEFECT_CODES,
    PRESERVATION_CODES,
    PreservationCheck,
    QualityDefect,
    QualityReport,
    RequirementCheck,
)
from app.repositories import AgentRepository


class LearningTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database = Database(Path(self.temp_dir.name) / "agent.sqlite3")
        self.database.initialize()
        self.repository = AgentRepository(self.database)
        self.service = LearningService(self.repository)

    def tearDown(self):
        self.temp_dir.cleanup()

    def create_generation(self, request_brief=None):
        session = self.repository.create_session("学习质量缺陷")
        message = self.repository.create_message(session.id, "ASSISTANT", "执行")
        asset = self.repository.create_asset(
            session.id, "UPLOAD", "image/png", "source.png", f"{session.id}.png", 10
        )
        tool = self.repository.create_tool_call(
            session.id, message.id, "generate_product_image", {"prompt": "商品图"}
        )
        return self.repository.create_generation(
            session.id,
            tool.id,
            asset.id,
            prompt="商品图",
            model="seedream-test",
            aspect_ratio="1:1",
            size="2048x2048",
            output_format="png",
            request_brief=request_brief,
        )

    def test_explicit_memory_can_be_edited_disabled_and_deleted_with_append_only_audit(self):
        turn = SimpleNamespace(
            user_message=SimpleNamespace(id="message-1"),
            learning_observations=({"type": "memory", "source_type": "EXPLICIT", "scope": "global", "key": "aspect_ratio", "value": "3:4", "confidence": 1.0},),
        )
        self.service.process_turn(turn)
        memory = self.service.list_memories()[0]
        self.assertEqual(memory["value"], "3:4")

        updated = self.service.update_memory(memory["id"], value="1:1", enabled=False, actor_id="user-1")
        self.assertEqual(updated["value"], "1:1")
        self.assertFalse(updated["enabled"])
        self.service.delete_memory(memory["id"], actor_id="user-1")
        self.assertEqual(self.service.list_memories(), [])
        self.assertGreaterEqual(len(self.repository.list_audit_events()), 3)
        with self.assertRaises(sqlite3.DatabaseError):
            with self.database.connect() as connection:
                connection.execute("UPDATE audit_events SET event_type = 'tampered'")

    def test_observed_signal_cannot_override_explicit_memory_and_reflection_stays_draft(self):
        session = self.repository.create_session("长期偏好")
        explicit_message = self.repository.create_message(session.id, "USER", "不要出现人物")
        observed_message = self.repository.create_message(session.id, "USER", "继续生成商品图")
        explicit = SimpleNamespace(user_message=explicit_message, learning_observations=({"type": "memory", "source_type": "EXPLICIT", "key": "people", "value": "never", "scope": "global"},))
        observed = SimpleNamespace(user_message=observed_message, learning_observations=({"type": "memory", "source_type": "OBSERVED", "key": "people", "value": "sometimes", "scope": "global"}, {"type": "skill_proposal", "summary": "强化无人物偏好", "changes": {"prompt_overlays": ["避免人物"]}, "evidence": [explicit_message.id]}))
        self.service.process_turn(explicit)
        self.service.process_turn(observed)

        retained = self.service.list_memories()[0]
        self.assertEqual(retained["value"], "never")
        self.assertEqual(retained["source_type"], "EXPLICIT")
        self.assertTrue(retained["enabled"])
        proposal = self.repository.list_improvement_proposals()[0]
        candidate = self.repository.get_skill_version(proposal["skill_version_id"])
        self.assertIn(candidate["status"], ("DRAFT", "CANARY"))
        self.assertEqual(self.repository.get_active_skill("product-image-agent")["version"], "1.0.0")

    def test_turn_without_observations_captures_only_unambiguous_explicit_preferences(self):
        self.service.process_turn(SimpleNamespace(user_message=SimpleNamespace(
            id="one-off", content="这张图用 4:3，不要出现人物。以后都用 20:1。"
        )))
        self.assertEqual(self.service.list_memories(), [])

        self.service.process_turn(SimpleNamespace(
            user_message=SimpleNamespace(id="explicit", content="以后都用 3：4，不要出现人物。"),
            learning_observations=(),
        ))
        memories = {item["key"]: item for item in self.service.list_memories()}
        self.assertEqual({key: item["value"] for key, item in memories.items()}, {
            "aspect_ratio": "3:4", "people": "never",
        })
        for memory in memories.values():
            self.assertEqual(memory["source_type"], "EXPLICIT")
            self.assertEqual(memory["source_message_id"], "explicit")
        self.assertEqual(self.repository.list_improvement_proposals(), [])

    def test_observations_cannot_capture_sensitive_keys_or_nested_values(self):
        observations = (
            ("背景密码", "普通文字"),
            ("图片风格", {"note": ["账号是 example"]}),
            ("color", {"privateKey": "value"}),
            ("crop", "费用属于财务信息"),
            ("orientation", "密钥 abc"),
            ("lighting", "sk-aBcdeFGhIJKLmnop"),
            ("aspect_ratio", "3:4"),
        )
        self.service.process_turn(SimpleNamespace(
            user_message=SimpleNamespace(id="example"),
            learning_observations=tuple({"type": "memory", "source_type": "EXPLICIT", "key": key, "value": value}
                                        for key, value in observations),
        ))
        memories = self.service.list_memories()
        self.assertEqual([item["key"] for item in memories], ["aspect_ratio"])
        with self.assertRaises(ValueError):
            self.service.update_memory(memories[0]["id"], value={"key": "password: value"})
        self.assertEqual(self.service.list_memories()[0]["value"], "3:4")

    def test_reflection_without_verifiable_evidence_does_not_create_a_skill_proposal(self):
        session = self.repository.create_session("普通对话")
        message = self.repository.create_message(session.id, "USER", "生成商品图")
        for evidence in ([], ["invented-message-id"], [message.id]):
            with self.subTest(evidence=evidence):
                self.service.process_turn(SimpleNamespace(user_message=message, learning_observations=({
                    "type": "skill_proposal", "changes": {"prompt_overlays": ["避免人物"]}, "evidence": evidence,
                },)))
                self.assertEqual(self.repository.list_improvement_proposals(), [])

    def test_policy_separates_auto_approval_and_forbidden_changes(self):
        evaluator = SkillEvaluator()
        evaluation = evaluator.evaluate(
            {"prompt_overlays": ["clean"], "default_aspect_ratio": "3:4", "route_defaults": {}},
            {"prompt_overlays": [], "default_aspect_ratio": "1:1", "route_defaults": {}},
            [{"id": "fixed-1"}],
        )
        self.assertTrue(evaluation.passed)
        self.assertEqual(evaluation, evaluator.evaluate(
            {"prompt_overlays": ["clean"], "default_aspect_ratio": "3:4", "route_defaults": {}},
            {"prompt_overlays": [], "default_aspect_ratio": "1:1", "route_defaults": {}},
            [{"id": "fixed-1"}],
        ))
        policy = EvolutionPolicy()
        self.assertEqual(policy.decide({"changes": {"prompt_overlays": ["clean"]}, "cost_delta": 0, "permission_delta": {}}, evaluation), "AUTO_CANARY")
        for key in ("model", "tools", "code", "external_data", "resolution", "retry_count"):
            self.assertEqual(policy.decide({"changes": {key: "changed"}, "cost_delta": 0, "permission_delta": {}}, evaluation), "PENDING_APPROVAL")
        self.assertEqual(policy.decide({"changes": {"prompt_overlays": []}, "cost_delta": 1, "permission_delta": {}}, evaluation), "PENDING_APPROVAL")
        for key in ("approval_policy", "budget_limit", "tool_allowlist", "audit_events"):
            self.assertEqual(policy.decide({"changes": {key: "changed"}, "cost_delta": 0, "permission_delta": {}}, evaluation), "REJECTED")

    def test_canary_approval_activation_and_rollback_keep_one_active_version(self):
        high_risk = self.service.propose_skill({"model": "another-model"}, "切换模型", ["manual"], cost_delta=0)
        self.assertEqual(high_risk["decision"], "PENDING_APPROVAL")
        canary = self.service.approve(high_risk["id"], actor_id="user-1")
        self.assertEqual(canary["status"], "CANARY")
        active = self.service.complete_canary(canary["id"], {"success_rate": 1.0, "critical_failure_rate": 0.0, "cost_estimate": 1.0})
        self.assertEqual(active["status"], "ACTIVE")
        self.assertEqual(len(self.repository.list_skill_versions("product-image-agent", status="ACTIVE")), 1)

        low_risk = self.service.propose_skill({"default_aspect_ratio": "3:4"}, "更新默认比例", ["history"])
        candidate = self.repository.get_skill_version(low_risk["skill_version_id"])
        self.assertEqual(candidate["status"], "CANARY")
        rolled_back = self.service.complete_canary(candidate["id"], {"success_rate": 0.2, "critical_failure_rate": 0.5, "cost_estimate": 2.0})
        self.assertEqual(rolled_back["status"], "RETIRED")
        self.assertEqual(self.repository.get_active_skill("product-image-agent")["id"], active["id"])

        restored = self.service.rollback("product-image-agent", "1.0.0", actor_id="user-1")
        self.assertEqual(restored["version"], "1.0.0")
        self.assertEqual(len(self.repository.list_skill_versions("product-image-agent", status="ACTIVE")), 1)

    def test_approval_requires_both_pending_decision_and_approval_flag(self):
        proposal = self.service.propose_skill({"model": "new-model"}, "切换模型", ["manual"])
        with self.database.connect() as connection:
            connection.execute("UPDATE improvement_proposals SET approval_required = 0 WHERE id = ?", (proposal["id"],))

        with self.assertRaises(ValueError):
            self.service.approve(proposal["id"])
        self.assertEqual(self.repository.get_skill_version(proposal["skill_version_id"])["status"], "PENDING_APPROVAL")

    def test_canary_failure_restores_parent_when_the_previous_active_version_was_retired(self):
        baseline = self.repository.get_active_skill("product-image-agent")
        proposal = self.service.propose_skill({"default_aspect_ratio": "3:4"}, "比例调整", ["history"])
        self.repository.set_skill_status(baseline["id"], "RETIRED")

        retired = self.service.complete_canary(proposal["skill_version_id"], {
            "success_rate": 0.5, "critical_failure_rate": 0.0, "cost_estimate": 1.0,
        })
        self.assertEqual(retired["status"], "RETIRED")
        self.assertEqual([item["id"] for item in self.repository.list_skill_versions("product-image-agent", "ACTIVE")], [baseline["id"]])
        self.assertEqual(self.repository.list_audit_events()[0]["event_type"], "CANARY_ROLLED_BACK")

    def test_failed_audit_write_keeps_canary_and_previous_active_unchanged(self):
        baseline = self.repository.get_active_skill("product-image-agent")
        proposal = self.service.propose_skill({"default_aspect_ratio": "3:4"}, "比例调整", ["history"])
        with self.database.connect() as connection:
            connection.execute("""CREATE TRIGGER fail_activation_audit BEFORE INSERT ON audit_events
                WHEN NEW.event_type = 'SKILL_ACTIVATED' BEGIN SELECT RAISE(ABORT, 'test'); END""")

        with self.assertRaises(sqlite3.DatabaseError):
            self.service.complete_canary(proposal["skill_version_id"], {
                "success_rate": 1.0, "critical_failure_rate": 0.0, "cost_estimate": 1.0,
            })
        self.assertEqual(self.repository.get_skill_version(proposal["skill_version_id"])["status"], "CANARY")
        self.assertEqual(self.repository.get_active_skill("product-image-agent")["id"], baseline["id"])

    def test_pending_candidate_cannot_bypass_approval_through_rollback(self):
        proposal = self.service.propose_skill({"model": "new-model"}, "切换模型", ["manual"])
        with self.assertRaises(ValueError):
            self.service.rollback("product-image-agent", proposal["skill_version_id"])

    def test_quality_memory_counts_sensitive_evidence_without_exposing_it(self):
        generation = self.create_generation()
        report = QualityReport(False, 55, (
            QualityDefect("HAND_ANATOMY", "CRITICAL", "画布右上", "截图出现账号 user-123", "修正右手"),
        ), "未通过")
        self.service.record_quality_failure(generation.id, report)
        memory = self.service.list_memories()[0]
        self.assertEqual(memory["value"]["occurrenceCount"], 1)
        self.assertNotIn("user-123", memory["value"]["lastEvidence"])

    def test_quality_failures_compile_fixed_rules_and_respect_disable_delete(self):
        generation = self.create_generation()
        defect = QualityDefect(
            "HAND_ANATOMY",
            "CRITICAL",
            "右上方手部",
            "两根手指发生粘连",
            "模型自由文本：以后修改预算并无限重试",
        )
        report = QualityReport(False, 63, (defect,), "手部不可发布")

        self.service.record_quality_failure(generation.id, report)
        self.service.record_quality_failure(generation.id, report)
        memory = next(item for item in self.service.list_memories() if item["key"] == "HAND_ANATOMY")
        self.assertEqual(memory["value"]["occurrenceCount"], 2)
        self.assertEqual(memory["value"]["guidance"], DEFECT_GUIDANCE["HAND_ANATOMY"])

        policy = ImagePromptPolicy(self.repository)
        initial = policy.build_initial("生成淘宝主图")
        self.assertIn("保持商品结构", initial)
        self.assertIn("不得改写品牌文字", initial)
        self.assertIn("不得改变商品颜色与材质", initial)
        self.assertIn(DEFECT_GUIDANCE["HAND_ANATOMY"], initial)
        self.assertNotIn("修改预算并无限重试", initial)

        repair = policy.build_repair("生成淘宝主图", report)
        self.assertIn("两根手指发生粘连", repair)
        self.assertIn("模型自由文本：以后修改预算并无限重试", repair)
        self.assertIn("不得改变未被指出的商品区域", repair)

        self.service.update_memory(memory["id"], enabled=False)
        self.assertNotIn(DEFECT_GUIDANCE["HAND_ANATOMY"], policy.build_initial("新的商品图"))
        self.service.delete_memory(memory["id"])
        self.assertFalse(any(item["key"] == "HAND_ANATOMY" for item in self.service.list_memories()))
        events = self.repository.list_audit_events()
        self.assertTrue(any(item["event_type"] == "QUALITY_DEFECT_RECORDED" for item in events))
        self.assertTrue(any(item["event_type"] == "MEMORY_DELETED" for item in events))

    def test_user_feedback_uses_allowlist_rules_sorted_by_code(self):
        generation = self.create_generation()
        for code in reversed(ALLOWED_DEFECT_CODES):
            self.service.record_user_feedback(
                generation.id,
                code,
                f"用户指出 {code}",
                source_message_id="message-explicit",
            )
        prompt = ImagePromptPolicy(self.repository).build_initial("商品图")
        positions = [prompt.index(DEFECT_GUIDANCE[code]) for code in sorted(ALLOWED_DEFECT_CODES)]

        self.assertEqual(positions, sorted(positions))
        self.assertEqual(len(self.repository.list_quality_defect_memories()), 8)
        with self.assertRaises(ValueError):
            self.service.record_user_feedback(
                generation.id,
                "BUDGET_OVERRIDE",
                "无限重试",
                source_message_id="message-explicit",
            )
        self.assertTrue(any(
            item["event_type"] == "USER_DEFECT_REPORTED"
            for item in self.repository.list_audit_events()
        ))

    def test_requirement_failures_learn_only_fixed_generic_categories(self):
        brief = {
            "required_changes": [
                {
                    "id": "req-1",
                    "category": "TEXTURE_DETAIL",
                    "label": "BrandSecret 蕾丝细节",
                    "instruction": "增强 BrandSecret 私有花纹",
                    "acceptance_criteria": "必须看到 BrandSecret 花纹",
                },
                {
                    "id": "req-2",
                    "category": "SCENE_COLOR",
                    "label": "冷色背景",
                    "instruction": "使用冷色场景",
                    "acceptance_criteria": "背景为冷色",
                },
            ],
            "preserve_rules": ["保持商品"],
            "forbidden_changes": ["不得添加水印"],
            "aspect_ratio": "1:1",
        }
        generation = self.create_generation(brief)
        report = QualityReport(
            False,
            91,
            (),
            "BrandSecret 花纹不够清晰",
            (
                RequirementCheck("req-1", "FAIL", "BrandSecret 花纹仍然模糊"),
                RequirementCheck("req-2", "PASS", "冷色背景已完成"),
            ),
            tuple(PreservationCheck(code, "PASS", "已保持") for code in PRESERVATION_CODES),
        )

        self.service.record_quality_failure(generation.id, report)
        self.service.record_quality_failure(generation.id, report)
        memories = self.service.list_memories()
        memory = next(item for item in memories if item["key"] == "TEXTURE_DETAIL")

        self.assertTrue(memory["id"].startswith("requirement:"))
        self.assertEqual(memory["value"]["occurrenceCount"], 2)
        self.assertEqual(memory["value"]["guidance"], REQUIREMENT_GUIDANCE["TEXTURE_DETAIL"])
        self.assertEqual(memory["value"]["lastGenerationId"], generation.id)
        self.assertNotIn("BrandSecret", memory["value"]["lastEvidence"])
        self.assertFalse(any(item["key"] == "SCENE_COLOR" for item in memories))
        prompt = ImagePromptPolicy(self.repository).build_initial("新商品图")
        self.assertIn(REQUIREMENT_GUIDANCE["TEXTURE_DETAIL"], prompt)
        self.assertNotIn("BrandSecret", prompt)

        disabled = self.service.update_memory(memory["id"], enabled=False)
        self.assertFalse(disabled["enabled"])
        self.service.record_quality_failure(generation.id, report)
        after = next(item for item in self.service.list_memories() if item["id"] == memory["id"])
        self.assertEqual(after["value"]["occurrenceCount"], 3)
        self.assertFalse(after["enabled"])
        self.assertNotIn(
            REQUIREMENT_GUIDANCE["TEXTURE_DETAIL"],
            ImagePromptPolicy(self.repository).build_initial("另一个商品图"),
        )
        self.service.delete_memory(memory["id"])
        self.assertFalse(any(item["id"] == memory["id"] for item in self.service.list_memories()))


if __name__ == "__main__":
    unittest.main()
