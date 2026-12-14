import unittest

from app.request_briefs import (
    FIXED_FORBIDDEN_CHANGE,
    FIXED_PRESERVE_RULE,
    BriefValidationError,
    normalize_direct_brief,
    resolve_requirement_selection,
)


def requirement(label, category="OTHER", instruction=None, acceptance=None):
    return {
        "category": category,
        "label": label,
        "instruction": instruction or f"执行{label}",
        "acceptance_criteria": acceptance or f"可见地完成{label}且不改变商品",
    }


class RequestBriefTests(unittest.TestCase):
    def test_direct_requirements_normalize_ids_whitespace_and_fixed_rules(self):
        brief = normalize_direct_brief(
            {
                "requirements": [
                    requirement("  提升   质感  ", "TEXTURE_DETAIL", " 增强  蕾丝细节 "),
                    requirement("冷色背景", "SCENE_COLOR"),
                ],
                "preserve_rules": [" 保持   原摆放 ", FIXED_PRESERVE_RULE],
                "forbidden_changes": ["不得新增文字"],
                "aspect_ratio": "3:4",
            },
            default_aspect_ratio="1:1",
        )

        self.assertEqual([item.id for item in brief.required_changes], ["req-1", "req-2"])
        self.assertEqual(brief.required_changes[0].label, "提升 质感")
        self.assertEqual(brief.required_changes[0].instruction, "增强 蕾丝细节")
        self.assertEqual(brief.aspect_ratio, "3:4")
        self.assertEqual(brief.preserve_rules.count(FIXED_PRESERVE_RULE), 1)
        self.assertIn("保持 原摆放", brief.preserve_rules)
        self.assertIn(FIXED_FORBIDDEN_CHANGE, brief.forbidden_changes)

    def test_invalid_direct_requirements_are_rejected(self):
        valid = requirement("提升质感", "TEXTURE_DETAIL")
        invalid_cases = (
            {"requirements": []},
            {"requirements": [valid] * 9},
            {"requirements": [valid, dict(valid)]},
            {"requirements": [{**valid, "extra": True}]},
            {"requirements": [{**valid, "category": "UNKNOWN"}]},
            {"requirements": [{**valid, "label": "   "}]},
            {"requirements": [{**valid, "instruction": "x" * 2001}]},
            {"requirements": [{**valid, "acceptance_criteria": "x" * 1001}]},
            {"requirements": [valid], "prompt": "不得混用"},
        )
        for arguments in invalid_cases:
            with self.subTest(arguments=arguments), self.assertRaises(BriefValidationError):
                normalize_direct_brief(arguments, default_aspect_ratio="1:1")

    def test_legacy_prompt_or_instruction_becomes_one_other_requirement(self):
        for key in ("prompt", "instruction"):
            with self.subTest(key=key):
                brief = normalize_direct_brief(
                    {key: "  改成   冷色科技背景  "}, default_aspect_ratio="4:3"
                )
                item = brief.required_changes[0]
                self.assertEqual(item.id, "req-1")
                self.assertEqual(item.category, "OTHER")
                self.assertEqual(item.instruction, "改成 冷色科技背景")
                self.assertIn("完整执行", item.acceptance_criteria)
                self.assertEqual(brief.aspect_ratio, "4:3")

    def test_select_all_and_partial_selection_preserve_persisted_order(self):
        requirement_set = {
            "id": "set-1",
            "session_id": "session-1",
            "source_generation_id": "generation-1",
            "requirements": [
                {"id": "req-1", **requirement("质感", "TEXTURE_DETAIL")},
                {"id": "req-2", **requirement("色调", "SCENE_COLOR")},
                {"id": "req-3", **requirement("构图", "COMPOSITION_LAYOUT")},
                {"id": "req-4", **requirement("清理", "DETAIL_CLEANUP")},
            ],
        }
        all_brief = resolve_requirement_selection(
            requirement_set,
            {"select_all": True, "aspect_ratio": "16:9"},
            session_id="session-1",
            source_generation_id="generation-1",
            default_aspect_ratio="1:1",
        )
        partial = resolve_requirement_selection(
            requirement_set,
            {"selected_requirement_ids": ["req-4", "req-2"]},
            session_id="session-1",
            source_generation_id="generation-1",
            default_aspect_ratio="1:1",
        )

        self.assertEqual([item.id for item in all_brief.required_changes], [
            "req-1", "req-2", "req-3", "req-4"
        ])
        self.assertEqual([item.id for item in partial.required_changes], ["req-2", "req-4"])
        self.assertEqual(all_brief.aspect_ratio, "16:9")

    def test_invalid_requirement_set_selection_is_rejected(self):
        requirement_set = {
            "id": "set-1",
            "session_id": "session-1",
            "source_generation_id": "generation-1",
            "requirements": [{"id": "req-1", **requirement("质感", "TEXTURE_DETAIL")}],
        }
        cases = (
            ({"select_all": False}, "session-1", "generation-1"),
            ({"selected_requirement_ids": []}, "session-1", "generation-1"),
            ({"selected_requirement_ids": ["req-1", "req-1"]}, "session-1", "generation-1"),
            ({"selected_requirement_ids": ["unknown"]}, "session-1", "generation-1"),
            ({"select_all": True, "selected_requirement_ids": ["req-1"]}, "session-1", "generation-1"),
            ({"select_all": True}, "other-session", "generation-1"),
            ({"select_all": True}, "session-1", "other-generation"),
        )
        for arguments, session_id, source_id in cases:
            with self.subTest(arguments=arguments), self.assertRaises(BriefValidationError):
                resolve_requirement_selection(
                    requirement_set,
                    arguments,
                    session_id=session_id,
                    source_generation_id=source_id,
                    default_aspect_ratio="1:1",
                )


if __name__ == "__main__":
    unittest.main()
