import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.config import Settings
from app.database import Database
from app.repositories import AgentRepository


class PersistenceTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.database_path = self.root / "agent.sqlite3"
        self.database = Database(self.database_path)
        self.database.initialize()
        self.repo = AgentRepository(self.database)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_database_connection_closes_on_context_exit(self):
        with self.database.connect() as connection:
            self.assertEqual(connection.execute("SELECT 1").fetchone()[0], 1)
            with self.assertRaisesRegex(RuntimeError, "rollback"):
                with self.database.connect() as abandoned:
                    abandoned.execute("BEGIN IMMEDIATE")
                    abandoned.execute("CREATE TABLE abandoned_test (id INTEGER)")
                    raise RuntimeError("rollback")
            self.assertIsNone(connection.execute(
                "SELECT name FROM sqlite_master WHERE name = 'abandoned_test'"
            ).fetchone())
        for closed in (connection, abandoned):
            with self.assertRaisesRegex(sqlite3.ProgrammingError, "closed database"):
                closed.execute("SELECT 1")

    def test_settings_from_env_separates_agent_plan_and_platform_credentials(self):
        with patch.dict(
            os.environ,
            {
                "ARK_API_KEY": "legacy-secret",
                "ARK_AGENT_API_KEY": "agent-secret",
                "ARK_IMAGE_API_KEY": "image-secret",
                "ARK_AGENT_BASE_URL": "https://ark.example/api/plan/v3",
                "ARK_IMAGE_BASE_URL": "https://ark.example/api/v3",
                "ARK_AGENT_MODEL": "agent-x",
            },
            clear=True,
        ):
            settings = Settings.from_env(self.root)

        self.assertEqual(settings.api_key, "legacy-secret")
        self.assertEqual(getattr(settings, "agent_api_key", None), "agent-secret")
        self.assertEqual(getattr(settings, "image_api_key", None), "image-secret")
        self.assertEqual(
            getattr(settings, "agent_base_url", None),
            "https://ark.example/api/plan/v3",
        )
        self.assertEqual(
            getattr(settings, "image_base_url", None),
            "https://ark.example/api/v3",
        )
        self.assertEqual(settings.agent_model, "agent-x")
        self.assertEqual(settings.image_model, "doubao-seedream-5-0-pro-260628")
        self.assertEqual(settings.data_dir, self.root / ".data")
        self.assertEqual(settings.database_path, self.root / ".data" / "creation-engine.sqlite3")
        self.assertEqual(settings.max_upload_bytes, 30 * 1024 * 1024)
        self.assertEqual(settings.max_paid_tools_per_turn, 1)

    def test_complete_conversation_graph_survives_new_database_instance(self):
        session = self.repo.create_session("香氛主图")
        user = self.repo.create_message(
            session.id, "USER", "生成暖色浴室场景", client_request_id="request-1"
        )
        assistant = self.repo.create_message(session.id, "ASSISTANT", "开始生成")
        asset = self.repo.create_asset(
            session.id,
            kind="UPLOAD",
            media_type="image/png",
            original_name="product.png",
            opaque_name="opaque-product.png",
            size_bytes=128,
        )
        tool = self.repo.create_tool_call(
            session.id,
            assistant.id,
            "generate_product_image",
            {"input_asset_id": asset.id, "prompt": "暖色浴室", "aspect_ratio": "3:4"},
        )
        self.repo.complete_tool_call(tool.id, {"status": "QUEUED"})
        generation = self.repo.create_generation(
            session.id,
            tool.id,
            asset.id,
            prompt="暖色浴室",
            model="seedream-test",
            aspect_ratio="3:4",
            size="2K",
            output_format="png",
        )

        reopened = AgentRepository(Database(self.database_path))

        self.assertEqual(reopened.get_session(session.id).title, "香氛主图")
        self.assertEqual([message.id for message in reopened.list_messages(session.id)], [user.id, assistant.id])
        self.assertEqual(reopened.get_asset(asset.id).opaque_name, "opaque-product.png")
        self.assertEqual(reopened.get_tool_call(tool.id).status, "COMPLETED")
        self.assertEqual(reopened.get_generation(generation.id).source_asset_id, asset.id)

    def test_generation_brief_and_requirement_set_round_trip(self):
        session = self.repo.create_session("双参考")
        message = self.repo.create_message(session.id, "ASSISTANT", "建议")
        source = self.repo.create_asset(
            session.id, "UPLOAD", "image/png", "root.png", "root-brief.png", 10
        )
        tool = self.repo.create_tool_call(
            session.id, message.id, "generate_product_image", {"requirements": []}
        )
        brief = {
            "required_changes": [
                {
                    "id": "req-1",
                    "category": "TEXTURE_DETAIL",
                    "label": "提升质感",
                    "instruction": "增强蕾丝细节",
                    "acceptance_criteria": "纹样清晰且结构不变",
                }
            ],
            "preserve_rules": ["保持商品结构"],
            "forbidden_changes": ["不得添加水印"],
            "aspect_ratio": "3:4",
        }
        generation = self.repo.create_generation(
            session.id,
            tool.id,
            source.id,
            prompt="结构化商品图",
            model="seedream-test",
            aspect_ratio="3:4",
            size="2K",
            output_format="png",
            root_source_asset_id=source.id,
            request_brief=brief,
        )

        requirement_set = self.repo.create_edit_requirement_set(
            session.id,
            generation.id,
            brief["required_changes"],
        )
        reopened = AgentRepository(Database(self.database_path))
        stored = reopened.get_generation(generation.id)
        stored_set = reopened.get_edit_requirement_set(requirement_set["id"])

        self.assertEqual(stored.root_source_asset_id, source.id)
        self.assertEqual(stored.request_brief, brief)
        self.assertEqual(stored_set["session_id"], session.id)
        self.assertEqual(stored_set["source_generation_id"], generation.id)
        self.assertEqual(stored_set["requirements"], brief["required_changes"])
        self.assertTrue(stored_set["created_at"])

    def test_duplicate_client_request_returns_original_message(self):
        session = self.repo.create_session("幂等")
        original = self.repo.create_message(session.id, "USER", "第一次", "same-request")
        duplicate = self.repo.create_message(session.id, "USER", "不应覆盖", "same-request")

        self.assertEqual(duplicate.id, original.id)
        self.assertEqual(duplicate.content, "第一次")
        self.assertEqual(len(self.repo.list_messages(session.id)), 1)

    def test_recovery_interrupts_only_queued_and_running_jobs(self):
        session = self.repo.create_session("恢复")
        message = self.repo.create_message(session.id, "ASSISTANT", "任务")
        asset = self.repo.create_asset(
            session.id, "UPLOAD", "image/png", "x.png", "x-opaque.png", 10
        )

        jobs = []
        for index, status in enumerate(("QUEUED", "RUNNING", "COMPLETED", "FAILED")):
            tool = self.repo.create_tool_call(
                session.id, message.id, "generate_product_image", {"index": index}
            )
            jobs.append(
                self.repo.create_generation(
                    session.id,
                    tool.id,
                    asset.id,
                    prompt=f"job-{index}",
                    model="seedream-test",
                    aspect_ratio="1:1",
                    size="2K",
                    output_format="png",
                    status=status,
                )
            )

        recovered = self.database.recover_interrupted_jobs()

        self.assertEqual(recovered, 2)
        refreshed = [self.repo.get_generation(job.id) for job in jobs]
        self.assertEqual([job.status for job in refreshed], ["FAILED", "FAILED", "COMPLETED", "FAILED"])
        self.assertEqual(refreshed[0].error_code, "INTERRUPTED")
        self.assertEqual(refreshed[1].error_code, "INTERRUPTED")
        self.assertIsNone(refreshed[2].error_code)

    def test_legacy_generation_rows_survive_idempotent_quality_migration(self):
        legacy_path = self.root / "legacy.sqlite3"
        connection = sqlite3.connect(str(legacy_path))
        try:
            connection.executescript(
                """
                CREATE TABLE generation_jobs (
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    tool_call_id TEXT NOT NULL,
                    source_asset_id TEXT NOT NULL,
                    parent_generation_id TEXT,
                    prompt TEXT NOT NULL,
                    status TEXT NOT NULL,
                    model TEXT NOT NULL,
                    aspect_ratio TEXT NOT NULL,
                    size TEXT NOT NULL,
                    output_format TEXT NOT NULL,
                    output_asset_id TEXT,
                    error_code TEXT,
                    error_message TEXT,
                    provider_request_id TEXT,
                    skill_version TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    completed_at TEXT
                );
                INSERT INTO generation_jobs(
                    id, session_id, tool_call_id, source_asset_id, prompt, status,
                    model, aspect_ratio, size, output_format, output_asset_id,
                    provider_request_id, created_at, updated_at, completed_at
                ) VALUES (
                    'legacy-generation', 'legacy-session', 'legacy-tool', 'legacy-source',
                    '旧商品图', 'COMPLETED', 'seedream-old', '1:1', '2048x2048',
                    'png', 'legacy-output', 'legacy-request', '2026-01-01',
                    '2026-01-01', '2026-01-01'
                );
                """
            )
        finally:
            connection.close()

        migrated = Database(legacy_path)
        migrated.initialize()
        migrated.initialize()
        generation = AgentRepository(migrated).get_generation("legacy-generation")

        self.assertEqual(generation.status, "COMPLETED")
        self.assertEqual(generation.output_asset_id, "legacy-output")
        self.assertEqual(generation.quality_status, "UNREVIEWED")
        self.assertEqual(generation.quality_source, "LEGACY")
        self.assertIsNone(generation.quality_score)
        self.assertEqual(generation.attempt_count, 0)
        self.assertIsNone(generation.root_source_asset_id)
        self.assertIsNone(generation.request_brief)

    def test_attempt_reviews_and_defect_memory_round_trip(self):
        session = self.repo.create_session("质量记录")
        message = self.repo.create_message(session.id, "ASSISTANT", "执行")
        source = self.repo.create_asset(
            session.id, "UPLOAD", "image/png", "source.png", "source-quality.png", 10
        )
        first_output = self.repo.create_asset(
            session.id, "GENERATION", "image/png", None, "first-quality.png", 20
        )
        second_output = self.repo.create_asset(
            session.id, "GENERATION", "image/png", None, "second-quality.png", 20
        )
        tool = self.repo.create_tool_call(
            session.id, message.id, "generate_product_image", {"prompt": "场景"}
        )
        generation = self.repo.create_generation(
            session.id,
            tool.id,
            source.id,
            prompt="场景",
            model="seedream-test",
            aspect_ratio="1:1",
            size="2048x2048",
            output_format="png",
        )
        self.assertEqual(generation.quality_status, "PENDING")

        first = self.repo.create_generation_attempt(
            generation.id, 1, source.id, "首次提示", status="RUNNING"
        )
        first = self.repo.complete_generation_attempt(
            first["id"],
            status="COMPLETED",
            output_asset_id=first_output.id,
            provider_request_id="image-request-1",
        )
        first_review = self.repo.create_quality_review(
            generation.id,
            first["id"],
            verdict="FAILED",
            score=63,
            defects=[{"code": "HAND_ANATOMY", "severity": "CRITICAL"}],
            requirement_checks=[
                {"requirement_id": "req-1", "status": "FAIL", "evidence": "细节未增强"}
            ],
            preservation_checks=[
                {"code": "PRODUCT_STRUCTURE", "status": "PASS", "evidence": "结构一致"}
            ],
            summary="手指粘连",
            reviewer_request_id="review-request-1",
        )
        second = self.repo.create_generation_attempt(
            generation.id, 2, first_output.id, "修复提示", status="RUNNING"
        )
        second = self.repo.complete_generation_attempt(
            second["id"],
            status="COMPLETED",
            output_asset_id=second_output.id,
            provider_request_id="image-request-2",
        )
        second_review = self.repo.create_quality_review(
            generation.id,
            second["id"],
            verdict="PASSED",
            score=92,
            defects=[],
            requirement_checks=[
                {"requirement_id": "req-1", "status": "PASS", "evidence": "细节已增强"}
            ],
            preservation_checks=[
                {"code": "PRODUCT_STRUCTURE", "status": "PASS", "evidence": "结构一致"}
            ],
            summary="可以发布",
            reviewer_request_id="review-request-2",
        )

        attempts = self.repo.list_generation_attempts(generation.id)
        self.assertEqual([item["attempt_number"] for item in attempts], [1, 2])
        self.assertEqual(attempts[0]["provider_request_id"], "image-request-1")
        self.assertEqual(attempts[1]["output_asset_id"], second_output.id)
        self.assertEqual(first_review["defects"][0]["code"], "HAND_ANATOMY")
        self.assertEqual(first_review["requirement_checks"][0]["status"], "FAIL")
        self.assertEqual(first_review["preservation_checks"][0]["code"], "PRODUCT_STRUCTURE")
        self.assertEqual(
            self.repo.get_latest_quality_review(generation.id)["id"], second_review["id"]
        )
        self.assertEqual(
            [item["id"] for item in self.repo.list_quality_reviews(generation.id)],
            [first_review["id"], second_review["id"]],
        )

        memory = self.repo.upsert_quality_defect_memory(
            "HAND_ANATOMY",
            "若画面出现手部，必须五指清晰分离。",
            "两根手指粘连",
            generation.id,
        )
        self.assertEqual(memory["occurrence_count"], 1)
        disabled = self.repo.update_quality_defect_memory(memory["id"], enabled=False)
        self.assertFalse(disabled["enabled"])
        repeated = self.repo.upsert_quality_defect_memory(
            "HAND_ANATOMY",
            "不得覆盖的模型自由文本",
            "再次粘连",
            generation.id,
        )
        self.assertEqual(repeated["occurrence_count"], 2)
        self.assertEqual(repeated["guidance"], "若画面出现手部，必须五指清晰分离。")
        self.assertFalse(repeated["enabled"])
        explicit = self.repo.upsert_quality_defect_memory(
            "HAND_ANATOMY",
            "仍不得覆盖",
            "用户明确反馈",
            generation.id,
            reenable=True,
        )
        self.assertTrue(explicit["enabled"])
        self.assertEqual(self.repo.list_quality_defect_memories()[0]["defect_code"], "HAND_ANATOMY")


if __name__ == "__main__":
    unittest.main()
