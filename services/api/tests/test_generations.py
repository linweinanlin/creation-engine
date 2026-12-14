import io
import os
import tempfile
import threading
import time
import unittest
import sqlite3
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

from app.config import Settings
from app.database import Database
from app.generations import GenerationService, GenerationWorker
from app.learning.service import LearningService
from app.media import MediaStore
from app.prompt_policy import ImagePromptPolicy
from app.promotion_layout import extract_promotion_layout, png_bytes as encode_png
from app.providers.base import GeneratedImage, ProviderError
from app.quality import (
    PRESERVATION_CODES,
    PreservationCheck,
    QualityDefect,
    QualityReport,
    QualityReviewError,
    QualityReviewResult,
    RequirementCheck,
)
from app.repositories import AgentRepository


def png_bytes(color=(80, 140, 220)) -> bytes:
    stream = io.BytesIO()
    Image.new("RGB", (10, 10), color).save(stream, "PNG")
    return stream.getvalue()


class RecordingProvider:
    def __init__(self, *, error=None, error_on_call=None, delay=0.0):
        self.error = error
        self.error_on_call = error_on_call
        self.delay = delay
        self.calls = []
        self.active = 0
        self.max_active = 0
        self.lock = threading.Lock()
        self.observer = None

    def generate(self, request):
        with self.lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            self.calls.append(request)
            if self.observer:
                self.observer()
            if self.delay:
                time.sleep(self.delay)
            if self.error and (self.error_on_call is None or len(self.calls) == self.error_on_call):
                raise self.error
            call_number = len(self.calls)
            return GeneratedImage(
                png_bytes((20 * call_number, 30 * call_number, 40 * call_number)),
                "image/png",
                f"provider-{call_number}",
            )
        finally:
            with self.lock:
                self.active -= 1


def preservation_checks(failed_code=None):
    return tuple(
        PreservationCheck(
            code,
            "FAIL" if code == failed_code else "PASS",
            "商品保持检查证据",
        )
        for code in PRESERVATION_CODES
    )


def passing_report(score=95, requirement_ids=("req-1",)):
    return QualityReport(
        True,
        score,
        (),
        "可以发布",
        tuple(RequirementCheck(item, "PASS", "要求已完成") for item in requirement_ids),
        preservation_checks(),
    )


def hand_failure(score=63, requirement_ids=("req-1",)):
    checks = tuple(
        RequirementCheck(
            item,
            "PASS" if len(requirement_ids) > 1 and index == 0 else "FAIL",
            "该要求已完成" if len(requirement_ids) > 1 and index == 0 else "该要求未完成",
        )
        for index, item in enumerate(requirement_ids)
    )
    return QualityReport(
        False,
        score,
        (
            QualityDefect(
                "HAND_ANATOMY",
                "CRITICAL",
                "右上方手部",
                "两根手指粘连",
                "仅修复手部为五根清晰分离的自然手指",
            ),
        ),
        "手部结构不可发布",
        checks,
        preservation_checks(),
    )


class SequenceReviewer:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.requests = []

    def review(self, request):
        self.requests.append(request)
        requirement_ids = tuple(
            item["id"] for item in (request.request_brief or {}).get("required_changes", [])
        )
        outcome = self.outcomes.pop(0) if self.outcomes else passing_report(
            requirement_ids=requirement_ids
        )
        if isinstance(outcome, Exception):
            raise outcome
        return QualityReviewResult(outcome, f"review-{len(self.requests)}")


class GenerationServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.settings = Settings(
            project_root=self.root,
            api_key="",
            agent_model="agent",
            image_model="seedream-test",
            data_dir=self.root / ".data",
            database_path=self.root / ".data" / "agent.sqlite3",
        )
        self.database = Database(self.settings.database_path)
        self.database.initialize()
        self.repo = AgentRepository(self.database)
        self.media = MediaStore(self.settings, self.repo)
        self.session = self.repo.create_session("生成")
        self.message = self.repo.create_message(self.session.id, "ASSISTANT", "执行")
        self.source = self.media.save_upload(
            self.session.id, "source.png", "image/png", io.BytesIO(png_bytes())
        )
        self.workers = []

    def tearDown(self):
        for worker in self.workers:
            worker.shutdown()
        self.temp_dir.cleanup()

    def build_service(self, provider, reviewer=None):
        learning = LearningService(self.repo)
        worker = GenerationWorker(
            self.repo,
            self.media,
            provider,
            reviewer or SequenceReviewer(),
            ImagePromptPolicy(self.repo),
            learning,
        )
        worker.start()
        self.workers.append(worker)
        return GenerationService(self.repo, worker, self.settings.image_model)

    def create_tool(self):
        return self.repo.create_tool_call(
            self.session.id, self.message.id, "generate_product_image", {"prompt": "场景"}
        )

    @staticmethod
    def structured_brief(aspect_ratio="3:4"):
        return {
            "required_changes": [
                {
                    "id": "req-1",
                    "category": "TEXTURE_DETAIL",
                    "label": "提升质感",
                    "instruction": "增强蕾丝和缝线细节",
                    "acceptance_criteria": "蕾丝纹样清晰且商品结构不变",
                },
                {
                    "id": "req-2",
                    "category": "SCENE_COLOR",
                    "label": "调整色调",
                    "instruction": "改为冷色背景",
                    "acceptance_criteria": "背景呈现冷色且商品颜色不变",
                },
            ],
            "preserve_rules": ["保持商品结构、颜色和材质"],
            "forbidden_changes": ["不得添加水印或虚构文字"],
            "aspect_ratio": aspect_ratio,
        }

    def wait_terminal(self, generation_id, timeout=3):
        deadline = time.time() + timeout
        while time.time() < deadline:
            job = self.repo.get_generation(generation_id)
            if job.status in ("COMPLETED", "FAILED"):
                return job
            time.sleep(0.01)
        self.fail(f"generation {generation_id} did not finish")

    def test_queued_running_completed_and_output_asset_are_durable(self):
        provider = RecordingProvider(delay=0.03)
        service = self.build_service(provider)
        tool = self.create_tool()
        observed = []
        provider.observer = lambda: observed.append(self.repo.list_generations(self.session.id)[0].status)

        queued = service.enqueue(tool.id, self.source.id, "暖色浴室", "3:4")
        completed = self.wait_terminal(queued.id)

        self.assertEqual(queued.status, "QUEUED")
        self.assertEqual(observed, ["RUNNING"])
        self.assertEqual(completed.status, "COMPLETED")
        self.assertEqual(completed.quality_status, "PASSED")
        self.assertEqual(completed.quality_score, 95)
        self.assertEqual(completed.attempt_count, 1)
        self.assertEqual(completed.size, "1728x2304")
        self.assertEqual(completed.provider_request_id, "provider-1")
        output = self.repo.get_asset(completed.output_asset_id)
        self.assertEqual(output.kind, "GENERATION")
        self.assertTrue(self.media.resolve_registered(output.opaque_name).is_file())
        attempts = self.repo.list_generation_attempts(completed.id)
        self.assertEqual(len(attempts), 1)
        self.assertEqual(attempts[0]["provider_request_id"], "provider-1")
        self.assertEqual(self.repo.get_latest_quality_review(completed.id)["verdict"], "PASSED")

    def test_initial_generation_persists_root_and_compiles_every_requirement(self):
        provider = RecordingProvider()
        service = self.build_service(provider)
        brief = self.structured_brief()

        completed = self.wait_terminal(service.enqueue(
            self.create_tool().id,
            self.source.id,
            "这段旧提示不应取代合同",
            "3:4",
            request_brief=brief,
        ).id)

        self.assertEqual(completed.root_source_asset_id, self.source.id)
        self.assertEqual(
            completed.request_brief["required_changes"], brief["required_changes"]
        )
        self.assertIn(brief["preserve_rules"][0], completed.request_brief["preserve_rules"])
        self.assertGreaterEqual(len(completed.request_brief["preserve_rules"]), 2)
        self.assertIn(
            brief["forbidden_changes"][0], completed.request_brief["forbidden_changes"]
        )
        self.assertEqual(len(provider.calls[0].source_images), 1)
        self.assertEqual(provider.calls[0].source_images[0].data, png_bytes())
        prompt = provider.calls[0].prompt
        for expected in (
            "req-1", "增强蕾丝和缝线细节", "蕾丝纹样清晰",
            "req-2", "改为冷色背景", "背景呈现冷色",
            "保持商品结构、颜色和材质", "不得添加水印或虚构文字",
        ):
            self.assertIn(expected, prompt)

    def test_high_score_lookalike_hero_triggers_layout_redesign(self):
        brief = self.structured_brief()
        brief["required_changes"].append({
            "id": "hero-layout",
            "category": "COMPOSITION_LAYOUT",
            "label": "主图类型 · 细节特写",
            "instruction": "重新组织商品位置与实物看点",
            "acceptance_criteria": "版式与原图有实质变化",
        })
        first = QualityReport(
            False, 95, (), "成品沿用原图摆位与光影",
            (
                RequirementCheck("req-1", "PASS", "纹理清楚"),
                RequirementCheck("req-2", "PASS", "符合指定冷色"),
                RequirementCheck("hero-layout", "FAIL", "商品摆位、投影和视觉重点都未改变"),
            ),
            preservation_checks(),
        )
        provider = RecordingProvider()
        service = self.build_service(provider, SequenceReviewer(first))
        result = self.wait_terminal(service.enqueue(
            self.create_tool().id, self.source.id, "重做商品主图", "3:4", request_brief=brief,
        ).id)

        self.assertEqual(result.quality_status, "PASSED")
        self.assertEqual(len(provider.calls), 2)
        self.assertIn("重做主图版式", provider.calls[1].prompt)
        self.assertIn("商品摆位、投影和视觉重点都未改变", provider.calls[1].prompt)
        self.assertEqual([row["verdict"] for row in self.repo.list_quality_reviews(result.id)], ["FAILED", "PASSED"])

    def test_edit_uses_root_then_previous_and_preserves_root_across_versions(self):
        provider = RecordingProvider()
        service = self.build_service(provider)
        original = self.wait_terminal(service.enqueue(
            self.create_tool().id, self.source.id, "原图", "3:4",
            request_brief=self.structured_brief(),
        ).id)
        first_output = self.repo.get_asset(original.output_asset_id)
        first_bytes = self.media.resolve_registered(first_output.opaque_name).read_bytes()

        edited = self.wait_terminal(service.enqueue(
            self.create_tool().id,
            original.output_asset_id,
            "第一次修改",
            "3:4",
            parent_generation_id=original.id,
            request_brief=self.structured_brief(),
        ).id)
        second_output = self.repo.get_asset(edited.output_asset_id)
        second_bytes = self.media.resolve_registered(second_output.opaque_name).read_bytes()
        edited_again = self.wait_terminal(service.enqueue(
            self.create_tool().id,
            edited.output_asset_id,
            "第二次修改",
            "3:4",
            parent_generation_id=edited.id,
            request_brief=self.structured_brief(),
        ).id)

        self.assertEqual(edited.root_source_asset_id, self.source.id)
        self.assertEqual(edited_again.root_source_asset_id, self.source.id)
        self.assertEqual(
            [image.data for image in provider.calls[1].source_images],
            [png_bytes(), first_bytes],
        )
        self.assertEqual(
            [image.data for image in provider.calls[2].source_images],
            [png_bytes(), second_bytes],
        )

    def test_edit_repair_uses_root_previous_candidate_and_reviews_same_references(self):
        setup_provider = RecordingProvider()
        setup_service = self.build_service(setup_provider)
        original = self.wait_terminal(setup_service.enqueue(
            self.create_tool().id, self.source.id, "原图", "3:4",
            request_brief=self.structured_brief(),
        ).id)
        previous_asset = self.repo.get_asset(original.output_asset_id)
        previous_bytes = self.media.resolve_registered(previous_asset.opaque_name).read_bytes()
        self.workers[-1].shutdown()

        provider = RecordingProvider()
        reviewer = SequenceReviewer(
            hand_failure(requirement_ids=("req-1", "req-2")),
            passing_report(requirement_ids=("req-1", "req-2")),
        )
        service = self.build_service(provider, reviewer)
        edited = self.wait_terminal(service.enqueue(
            self.create_tool().id,
            original.output_asset_id,
            "修改",
            "3:4",
            parent_generation_id=original.id,
            request_brief=self.structured_brief(),
        ).id)
        first_candidate = provider.calls and png_bytes((20, 30, 40))

        self.assertEqual(edited.status, "COMPLETED")
        self.assertEqual(
            [image.data for image in provider.calls[0].source_images],
            [png_bytes(), previous_bytes],
        )
        self.assertEqual(
            [image.data for image in provider.calls[1].source_images],
            [png_bytes(), previous_bytes, first_candidate],
        )
        self.assertEqual(reviewer.requests[0].source.data, png_bytes())
        self.assertEqual(reviewer.requests[0].previous.data, previous_bytes)
        self.assertEqual(reviewer.requests[1].previous.data, previous_bytes)
        self.assertEqual(reviewer.requests[1].candidate.data, png_bytes((40, 60, 80)))
        self.assertEqual(reviewer.requests[0].request_brief, edited.request_brief)
        repair_prompt = provider.calls[1].prompt
        self.assertIn("req-2", repair_prompt)
        self.assertIn("改为冷色背景", repair_prompt)
        self.assertNotIn("增强蕾丝和缝线细节", repair_prompt)
        self.assertIn("冻结已通过要求：req-1", repair_prompt)
        reviews = self.repo.list_quality_reviews(edited.id)
        self.assertEqual([item["verdict"] for item in reviews], ["FAILED", "PASSED"])
        self.assertEqual(reviews[0]["requirement_checks"][1]["status"], "FAIL")
        self.assertEqual(reviews[1]["preservation_checks"][0]["status"], "PASS")

    def test_unsafe_root_chains_stop_before_image_provider(self):
        provider = RecordingProvider()
        service = self.build_service(provider)
        other_session = self.repo.create_session("其他")
        other_asset = self.media.save_upload(
            other_session.id, "other.png", "image/png", io.BytesIO(png_bytes((1, 2, 3)))
        )
        source_generation = self.repo.create_generation(
            self.session.id,
            self.create_tool().id,
            self.source.id,
            prompt="历史",
            model="seedream-test",
            aspect_ratio="1:1",
            size="2048x2048",
            output_format="png",
            status="COMPLETED",
        )
        connection = sqlite3.connect(self.settings.database_path)
        try:
            connection.execute(
                "UPDATE generation_jobs SET root_source_asset_id = ? WHERE id = ?",
                (other_asset.id, source_generation.id),
            )
            connection.commit()
        finally:
            connection.close()
        with self.assertRaises(ValueError):
            service.enqueue(
                self.create_tool().id,
                self.source.id,
                "跨会话根图",
                "1:1",
                parent_generation_id=source_generation.id,
            )

        first = self.repo.create_generation(
            self.session.id, self.create_tool().id, self.source.id, prompt="a",
            model="seedream-test", aspect_ratio="1:1", size="2048x2048",
            output_format="png", status="COMPLETED",
        )
        second = self.repo.create_generation(
            self.session.id, self.create_tool().id, self.source.id, prompt="b",
            model="seedream-test", aspect_ratio="1:1", size="2048x2048",
            output_format="png", status="COMPLETED", parent_generation_id=first.id,
        )
        connection = sqlite3.connect(self.settings.database_path)
        try:
            connection.execute(
                "UPDATE generation_jobs SET parent_generation_id = ? WHERE id = ?",
                (second.id, first.id),
            )
            connection.commit()
        finally:
            connection.close()
        with self.assertRaises(ValueError):
            self.repo.resolve_root_source_asset_id(first.id)

        unsafe = self.repo.create_generation(
            self.session.id, self.create_tool().id, self.source.id, prompt="历史编辑",
            model="seedream-test", aspect_ratio="1:1", size="2048x2048",
            output_format="png", parent_generation_id=first.id,
        )
        service.worker.submit(unsafe.id).result(timeout=3)
        invalid = self.repo.get_generation(unsafe.id)
        self.assertEqual((invalid.status, invalid.error_code, invalid.quality_source),
                         ("FAILED", "LEGACY_ROOT_UNRESOLVED", "LEGACY"))
        self.assertIn("重新上传商品原图", invalid.error_message)
        self.assertEqual(provider.calls, [])

    def test_failed_review_repairs_once_and_second_review_passes(self):
        provider = RecordingProvider()
        reviewer = SequenceReviewer(hand_failure(), passing_report(92))
        service = self.build_service(provider, reviewer)

        completed = self.wait_terminal(
            service.enqueue(self.create_tool().id, self.source.id, "模特展示商品", "3:4").id
        )

        self.assertEqual(completed.status, "COMPLETED")
        self.assertEqual(completed.quality_status, "PASSED")
        self.assertEqual(completed.quality_score, 92)
        self.assertEqual(completed.attempt_count, 2)
        self.assertEqual(len(provider.calls), 2)
        self.assertEqual(len(reviewer.requests), 2)
        self.assertEqual(len(provider.calls[1].source_images), 2)
        attempts = self.repo.list_generation_attempts(completed.id)
        self.assertEqual([item["attempt_number"] for item in attempts], [1, 2])
        self.assertEqual([item["provider_request_id"] for item in attempts], ["provider-1", "provider-2"])
        self.assertEqual(self.repo.get_latest_quality_review(completed.id)["verdict"], "PASSED")
        memory = self.repo.list_quality_defect_memories()[0]
        self.assertEqual(memory["defect_code"], "HAND_ANATOMY")

    def test_two_failed_reviews_stop_without_third_image_and_keep_candidate(self):
        provider = RecordingProvider()
        reviewer = SequenceReviewer(hand_failure(), hand_failure(58))
        service = self.build_service(provider, reviewer)

        failed = self.wait_terminal(
            service.enqueue(self.create_tool().id, self.source.id, "模特展示商品", "1:1").id
        )

        self.assertEqual(failed.status, "FAILED")
        self.assertEqual(failed.quality_status, "FAILED")
        self.assertEqual(failed.error_code, "QUALITY_GATE_FAILED")
        self.assertEqual(failed.attempt_count, 2)
        self.assertIsNotNone(failed.output_asset_id)
        self.assertEqual(len(provider.calls), 2)
        self.assertEqual(len(reviewer.requests), 2)
        self.assertEqual(len(self.repo.list_generation_attempts(failed.id)), 2)
        self.assertEqual(self.repo.get_latest_quality_review(failed.id)["score"], 58)
        self.assertIn("严重缺陷：手部结构异常", failed.error_message)
        self.assertIn("1 项要求未完成", failed.error_message)
        self.assertIn("下一步", failed.error_message)
        self.assertNotIn("手部结构不可发布", failed.error_message)

    def test_quality_error_stops_after_first_candidate_without_repair(self):
        provider = RecordingProvider()
        reviewer = SequenceReviewer(QualityReviewError("invalid json"))
        service = self.build_service(provider, reviewer)

        failed = self.wait_terminal(
            service.enqueue(self.create_tool().id, self.source.id, "场景", "1:1").id
        )

        self.assertEqual(failed.status, "FAILED")
        self.assertEqual(failed.quality_status, "ERROR")
        self.assertEqual(failed.error_code, "QUALITY_REVIEW_ERROR")
        self.assertEqual(failed.attempt_count, 1)
        self.assertIsNotNone(failed.output_asset_id)
        self.assertEqual(len(provider.calls), 1)
        self.assertEqual(len(reviewer.requests), 1)
        self.assertIsNone(self.repo.get_latest_quality_review(failed.id))

    def test_quality_retry_checks_same_candidate_without_another_image_call(self):
        provider = RecordingProvider()
        reviewer = SequenceReviewer(QualityReviewError("malformed"), passing_report())
        service = self.build_service(provider, reviewer)
        failed = self.wait_terminal(
            service.enqueue(self.create_tool().id, self.source.id, "场景", "1:1").id
        )
        service.retry_quality(failed.id)
        reviewed = self.wait_terminal(failed.id)
        self.assertEqual(reviewed.quality_status, "PASSED")
        self.assertEqual(reviewed.output_asset_id, failed.output_asset_id)
        self.assertEqual(reviewed.provider_request_id, "review-2")
        self.assertEqual(self.repo.get_latest_quality_review(reviewed.id)["reviewer_request_id"], "review-2")
        self.assertEqual(self.repo.list_generation_attempts(reviewed.id)[0]["provider_request_id"], "provider-1")
        self.assertEqual(len(provider.calls), 1)
        self.assertEqual(reviewer.requests[0].candidate, reviewer.requests[1].candidate)
        self.assertEqual(reviewed.attempt_count, 1)

    def test_promotional_generation_persists_editable_layers_and_measured_geometry(self):
        from dataclasses import asdict

        original = Image.new("RGBA", (160, 240))
        ImageDraw.Draw(original).rectangle((30, 30, 120, 210), fill="#105BBA")
        product = self.media.save_upload(
            self.session.id, "product.png", "image/png", io.BytesIO(encode_png(original))
        )
        provider, reviewer = RecordingProvider(), SequenceReviewer()
        service = self.build_service(provider, reviewer)
        brief = self.structured_brief("3:4")
        brief["promotion_layout"] = asdict(extract_promotion_layout(
            "生成促销主图。主体占画面高度60%，底部促销区占22%，主标题「好物精选」。"
        ))
        job = service.enqueue(
            self.create_tool().id, product.id, "促销主图", "3:4", resolution="1K", request_brief=brief
        )
        result = self.wait_terminal(job.id)
        self.assertEqual(result.quality_status, "PASSED", result.error_message)
        layers = {layer["id"]: layer for layer in result.design["layers"]}
        self.assertEqual(result.design["height"], 1024)
        self.assertEqual(layers["product"]["height"], 614)
        self.assertEqual(layers["footer"]["height"], 225)
        self.assertEqual(layers["title"]["content"], "好物精选")
        self.assertEqual(provider.calls[0].source_images, ())
        self.assertIn("仅生成", provider.calls[0].prompt)
        self.assertEqual(reviewer.requests[0].layout_measurements, result.design["measurements"])
        self.assertEqual(len(provider.calls), 1)

        message = self.repo.create_message(self.session.id, "USER", "商品提高到画面高度65%")
        edit_tool = self.repo.create_tool_call(self.session.id, message.id, "edit_previous_image", {})
        brief["promotion_layout"]["product_percent"] = 65
        edited = service.enqueue(
            edit_tool.id, result.output_asset_id, "放大商品", "3:4",
            parent_generation_id=result.id, resolution="1K", request_brief=brief,
        )
        edited = self.wait_terminal(edited.id)
        self.assertEqual(edited.quality_status, "PASSED", edited.error_message)
        self.assertAlmostEqual(edited.design["measurements"]["product_percent"], 65, delta=0.05)
        self.assertEqual(len(provider.calls), 1)

        reviewer.outcomes.append(hand_failure(requirement_ids=("req-1", "req-2")))
        cached_repair = self.wait_terminal(service.enqueue(
            edit_tool.id, result.output_asset_id, "放大商品", "3:4",
            parent_generation_id=result.id, resolution="1K", request_brief=brief,
        ).id)
        self.assertEqual(cached_repair.quality_status, "PASSED", cached_repair.error_message)
        self.assertEqual(cached_repair.attempt_count, 2)
        self.assertEqual(len(provider.calls), 2)
        self.assertIn("只参考与空背景有关的纠正意见", provider.calls[-1].prompt)

        reviewer.outcomes.extend((hand_failure(requirement_ids=("req-1", "req-2")),))
        repaired = self.wait_terminal(service.enqueue(
            self.create_tool().id, product.id, "促销主图", "3:4", resolution="1K", request_brief=brief
        ).id)
        self.assertEqual(repaired.quality_status, "PASSED")
        self.assertEqual(repaired.attempt_count, 2)
        reused = self.wait_terminal(service.enqueue(
            self.create_tool().id, product.id, "新的促销主图", "3:4", resolution="1K", request_brief=brief
        ).id)
        self.assertEqual(reused.quality_status, "PASSED")
        self.assertIn("不出现手、手臂或人体剪影", provider.calls[-1].prompt)

    def test_repair_preserves_passed_parts_of_partial_layout_requirement(self):
        brief = {
            **self.structured_brief(),
            "required_changes": [{
                "id": "hero-layout", "category": "COMPOSITION_LAYOUT", "label": "主图版式",
                "instruction": "商品居中，标题区留白", "acceptance_criteria": "商品完整，标题区清晰",
            }],
        }
        report = replace(
            hand_failure(requirement_ids=("hero-layout",)), defects=(),
            requirement_checks=(RequirementCheck("hero-layout", "PARTIAL", "商品已居中，标题区留白不足"),),
        )
        prompt = ImagePromptPolicy(self.repo).build_repair(brief, report)
        self.assertIn("冻结该要求中已通过的部分", prompt)
        self.assertIn("只修未完成部分", prompt)
        self.assertNotIn("重做主图版式", prompt)

    def test_incomplete_itemized_review_stops_without_repair(self):
        provider = RecordingProvider()
        malformed = QualityReport(True, 95, (), "看似通过但没有逐项证据")
        service = self.build_service(provider, SequenceReviewer(malformed))

        failed = self.wait_terminal(
            service.enqueue(self.create_tool().id, self.source.id, "场景", "1:1").id
        )

        self.assertEqual(failed.status, "FAILED")
        self.assertEqual(failed.quality_status, "ERROR")
        self.assertEqual(failed.error_code, "QUALITY_REVIEW_ERROR")
        self.assertEqual(len(provider.calls), 1)
        self.assertIsNone(self.repo.get_latest_quality_review(failed.id))

    def test_repair_provider_failure_preserves_completed_first_attempt(self):
        provider = RecordingProvider(
            error=ProviderError("RATE_LIMIT", "修复调用限流", "image-error-2"),
            error_on_call=2,
        )
        service = self.build_service(provider, SequenceReviewer(hand_failure()))

        failed = self.wait_terminal(
            service.enqueue(self.create_tool().id, self.source.id, "模特展示", "1:1").id
        )

        self.assertEqual(failed.status, "FAILED")
        self.assertEqual(failed.quality_status, "ERROR")
        self.assertEqual(failed.error_code, "RATE_LIMIT")
        self.assertEqual(failed.attempt_count, 2)
        self.assertIsNotNone(failed.output_asset_id)
        attempts = self.repo.list_generation_attempts(failed.id)
        self.assertEqual([item["status"] for item in attempts], ["COMPLETED", "FAILED"])
        self.assertEqual(attempts[1]["provider_request_id"], "image-error-2")
        self.assertEqual(len(provider.calls), 2)

    def test_failure_is_persisted_and_never_automatically_retried(self):
        provider = RecordingProvider(error=ProviderError("RATE_LIMIT", "稍后再试", "r-1", True))
        service = self.build_service(provider)
        queued = service.enqueue(self.create_tool().id, self.source.id, "失败", "1:1")

        failed = self.wait_terminal(queued.id)

        self.assertEqual(failed.status, "FAILED")
        self.assertEqual(failed.error_code, "RATE_LIMIT")
        self.assertEqual(failed.error_message, "稍后再试")
        self.assertEqual(len(provider.calls), 1)
        self.assertIsNone(failed.output_asset_id)
        self.assertEqual(failed.quality_status, "ERROR")
        self.assertEqual(failed.attempt_count, 1)
        self.assertEqual(self.repo.list_generation_attempts(failed.id)[0]["status"], "FAILED")

    def test_failure_message_redacts_split_provider_credentials(self):
        provider = RecordingProvider(
            error=ProviderError(
                "PROVIDER_ERROR",
                "agent-secret and image-secret must never be stored",
            )
        )
        with patch.dict(
            os.environ,
            {
                "ARK_AGENT_API_KEY": "agent-secret",
                "ARK_IMAGE_API_KEY": "image-secret",
            },
            clear=True,
        ):
            service = self.build_service(provider)
            queued = service.enqueue(self.create_tool().id, self.source.id, "失败", "1:1")
            failed = self.wait_terminal(queued.id)

        self.assertNotIn("agent-secret", failed.error_message)
        self.assertNotIn("image-secret", failed.error_message)

    def test_unexpected_failure_logs_stack_without_raw_payload(self):
        raw = r"agent-secret C:\Users\Private Folder\source.png data:image/png;base64,SECRETIMAGE"
        provider = RecordingProvider(error=RuntimeError(raw))
        service = self.build_service(provider)

        with self.assertLogs("app.generations", level="ERROR") as captured:
            queued = service.enqueue(self.create_tool().id, self.source.id, "失败", "1:1")
            failed = self.wait_terminal(queued.id)

        self.assertEqual(failed.error_code, "LOCAL_FAILURE")
        self.assertEqual(failed.error_message, "本地生成流程失败，请检查图片文件和磁盘空间。")
        log = "\n".join(captured.output)
        for detail in ("Traceback", "RuntimeError", "in generate", queued.id):
            self.assertIn(detail, log)
        for private in ("agent-secret", "Private Folder", "SECRETIMAGE", str(self.root)):
            self.assertNotIn(private, log)

    def test_provider_user_error_redacts_image_payload_and_paths_with_spaces(self):
        provider = RecordingProvider(error=ProviderError(
            "PROVIDER_ERROR", r"图片无效 data:image/png;base64,SECRETIMAGE C:\Users\Private Folder\source.png",
        ))
        service = self.build_service(provider)
        queued = service.enqueue(self.create_tool().id, self.source.id, "失败", "1:1")
        failed = self.wait_terminal(queued.id)
        self.assertIn("图片无效", failed.error_message)
        self.assertNotIn("SECRETIMAGE", failed.error_message)
        self.assertNotIn("Private Folder", failed.error_message)

    def test_manual_retry_creates_new_job_and_preserves_parent(self):
        failing = RecordingProvider(error=ProviderError("PROVIDER_ERROR", "失败"))
        service = self.build_service(failing)
        original = self.wait_terminal(
            service.enqueue(self.create_tool().id, self.source.id, "原始", "4:3").id
        )
        self.workers[-1].shutdown()
        succeeding = RecordingProvider()
        retry_service = self.build_service(succeeding)
        retry_tool = self.create_tool()

        retried = retry_service.retry(original.id, retry_tool.id)
        completed = self.wait_terminal(retried.id)

        self.assertNotEqual(retried.id, original.id)
        self.assertEqual(completed.parent_generation_id, original.id)
        self.assertEqual(completed.prompt, original.prompt)
        self.assertEqual(original.status, "FAILED")
        self.assertEqual(len(succeeding.calls), 1)

    def test_single_worker_never_runs_two_provider_calls_concurrently(self):
        provider = RecordingProvider(delay=0.08)
        service = self.build_service(provider)
        first = service.enqueue(self.create_tool().id, self.source.id, "一", "16:9")
        second = service.enqueue(self.create_tool().id, self.source.id, "二", "9:16")

        self.wait_terminal(first.id)
        self.wait_terminal(second.id)

        self.assertEqual(provider.max_active, 1)
        self.assertEqual(len(provider.calls), 2)

    def test_1k_is_only_used_when_explicitly_requested(self):
        provider = RecordingProvider()
        service = self.build_service(provider)
        regular = service.enqueue(self.create_tool().id, self.source.id, "常规", "1:1")
        acceptance = service.enqueue(
            self.create_tool().id, self.source.id, "验收", "1:1", resolution="1K"
        )
        self.wait_terminal(regular.id)
        self.wait_terminal(acceptance.id)

        self.assertEqual(self.repo.get_generation(regular.id).size, "2048x2048")
        self.assertEqual(self.repo.get_generation(acceptance.id).size, "1024x1024")
        self.assertEqual([call.size for call in provider.calls], ["2048x2048", "1024x1024"])

    def test_recovery_marks_interrupted_jobs_without_submitting_them(self):
        tool = self.create_tool()
        queued = self.repo.create_generation(
            self.session.id,
            tool.id,
            self.source.id,
            prompt="中断",
            model=self.settings.image_model,
            aspect_ratio="1:1",
            size="2048x2048",
            output_format="png",
        )
        provider = RecordingProvider()

        self.assertEqual(self.database.recover_interrupted_jobs(), 1)
        learning = LearningService(self.repo)
        worker = GenerationWorker(
            self.repo,
            self.media,
            provider,
            SequenceReviewer(),
            ImagePromptPolicy(self.repo),
            learning,
        )
        worker.start()
        self.workers.append(worker)
        time.sleep(0.05)

        self.assertEqual(self.repo.get_generation(queued.id).error_code, "INTERRUPTED")
        self.assertEqual(self.repo.get_generation(queued.id).quality_status, "ERROR")
        self.assertEqual(provider.calls, [])


    def test_quality_retry_is_limited_to_one_and_clears_stale_score(self):
        reviewer = SequenceReviewer(QualityReviewError("malformed"), QualityReviewError("malformed"))
        service = self.build_service(RecordingProvider(), reviewer)
        failed = self.wait_terminal(
            service.enqueue(self.create_tool().id, self.source.id, "场景", "1:1").id
        )
        self.assertEqual("ERROR", failed.quality_status)
        self.assertIsNone(failed.quality_score)

        service.retry_quality(failed.id)
        retried = self.wait_terminal(failed.id)
        self.assertEqual("ERROR", retried.quality_status)
        self.assertIsNone(retried.quality_score)
        self.assertEqual(1, retried.quality_retry_count)
        self.assertEqual("QUALITY_REVIEW_ERROR", retried.error_code)

        with self.assertRaises(ValueError):
            service.retry_quality(retried.id)
        self.assertEqual(2, len(reviewer.requests))

    def test_interrupted_generation_cannot_be_adopted(self):
        service = self.build_service(RecordingProvider())
        job = self.wait_terminal(
            service.enqueue(self.create_tool().id, self.source.id, "场景", "1:1").id
        )
        self.repo.update_generation(
            job.id, status="FAILED", quality_status="ERROR", error_code="INTERRUPTED"
        )
        with self.assertRaises(ValueError):
            self.repo.set_generation_adoption(job.id, True)

    def test_replacing_output_asset_revokes_existing_adoption(self):
        service = self.build_service(RecordingProvider())
        job = self.wait_terminal(
            service.enqueue(self.create_tool().id, self.source.id, "场景", "1:1").id
        )
        adopted = self.repo.set_generation_adoption(job.id, True)
        self.assertIsNotNone(adopted.human_adopted_at)
        replacement = self.media.save_upload(
            self.session.id, "replacement.png", "image/png", io.BytesIO(png_bytes((1, 2, 3)))
        )
        self.repo.update_generation(job.id, output_asset_id=replacement.id)
        updated = self.repo.get_generation(job.id)
        self.assertIsNone(updated.human_adopted_at)
        revoked = [
            event for event in self.repo.list_audit_events()
            if event["event_type"] == "GENERATION_ADOPTION_REVOKED" and event["target_id"] == job.id
        ]
        self.assertEqual(1, len(revoked))


if __name__ == "__main__":
    unittest.main()
