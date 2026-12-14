import io
import json
import unittest
from dataclasses import replace

from PIL import Image, ImageDraw

from app.providers.base import AgentCompletion, AgentToolCall, InlineImage, ProviderError
from app.quality import (
    ALLOWED_DEFECT_CODES,
    PASS_SCORE,
    ImageQualityReviewer,
    QualityReviewError,
    QualityReviewRequest,
    TestImageQualityReviewer,
    parse_quality_report,
)


def report_payload(**changes):
    payload = {
        "passed": False,
        "score": 63,
        "requirement_checks": [
            {
                "requirement_id": "req-1",
                "status": "FAIL",
                "evidence": "要求的细节没有完成",
            }
        ],
        "preservation_checks": [
            {"code": "PRODUCT_STRUCTURE", "status": "PASS", "evidence": "商品结构一致"},
            {"code": "TEXT_LOGO", "status": "PASS", "evidence": "文字与标识一致"},
            {"code": "COLOR_MATERIAL", "status": "PASS", "evidence": "颜色材质一致"},
            {"code": "UNREQUESTED_CHANGE", "status": "PASS", "evidence": "未见无关改动"},
        ],
        "defects": [
            {
                "code": "HAND_ANATOMY",
                "severity": "CRITICAL",
                "region": "右上方手部",
                "evidence": "两根手指发生粘连",
                "repair_instruction": "仅修复手部为五根清晰分离的自然手指",
            }
        ],
        "summary": "手部结构不可用于商业发布",
    }
    payload.update(changes)
    return payload


class RecordingAgentProvider:
    def __init__(self, completion):
        self.completion = completion
        self.requests = []

    def complete(self, request):
        self.requests.append(request)
        return self.completion


class QualityParserTests(unittest.TestCase):
    def test_parses_allowlisted_report(self):
        report = parse_quality_report(
            json.dumps(report_payload(), ensure_ascii=False),
            required_requirement_ids=("req-1",),
        )

        self.assertFalse(report.passed)
        self.assertEqual(report.score, 63)
        self.assertEqual(report.defects[0].code, "HAND_ANATOMY")
        self.assertEqual(report.defects[0].severity, "CRITICAL")
        self.assertEqual(report.requirement_checks[0].status, "FAIL")
        self.assertEqual(report.preservation_checks[0].code, "PRODUCT_STRUCTURE")
        self.assertEqual(report.summary, "手部结构不可用于商业发布")
        self.assertEqual(PASS_SCORE, 85)
        self.assertEqual(
            ALLOWED_DEFECT_CODES,
            (
                "PRODUCT_STRUCTURE",
                "HAND_ANATOMY",
                "HUMAN_ANATOMY",
                "TEXT_LOGO",
                "COLOR_MATERIAL",
                "COMPOSITION",
                "ARTIFACT",
                "WATERMARK",
            ),
        )

    def test_rejects_unknown_fields_and_codes(self):
        with self.assertRaises(QualityReviewError):
            parse_quality_report(
                json.dumps({**report_payload(), "reasoning": "hidden"}),
                required_requirement_ids=("req-1",),
            )
        unknown = report_payload()
        unknown["defects"][0]["code"] = "SECRET_PROMPT"
        with self.assertRaises(QualityReviewError):
            parse_quality_report(json.dumps(unknown), required_requirement_ids=("req-1",))
        extra_defect = report_payload()
        extra_defect["defects"][0]["confidence"] = 0.9
        with self.assertRaises(QualityReviewError):
            parse_quality_report(json.dumps(extra_defect), required_requirement_ids=("req-1",))

    def test_rejects_out_of_range_scores_and_oversized_text(self):
        for score in (-1, 101, True):
            with self.subTest(score=score), self.assertRaises(QualityReviewError):
                parse_quality_report(
                    json.dumps(report_payload(score=score)),
                    required_requirement_ids=("req-1",),
                )
        with self.assertRaises(QualityReviewError):
            parse_quality_report(
                json.dumps(report_payload(summary="x" * 501)),
                required_requirement_ids=("req-1",),
            )
        with self.assertRaises(QualityReviewError):
            parse_quality_report(
                json.dumps(report_payload(defects=report_payload()["defects"] * 21)),
                required_requirement_ids=("req-1",),
            )

    def test_rejects_passing_report_with_critical_defect(self):
        with self.assertRaises(QualityReviewError):
            parse_quality_report(
                json.dumps(report_payload(passed=True, score=95)),
                required_requirement_ids=("req-1",),
            )
        with self.assertRaises(QualityReviewError):
            parse_quality_report(
                json.dumps(report_payload(
                    passed=True, score=84, defects=[],
                    requirement_checks=[{
                        "requirement_id": "req-1", "status": "PASS", "evidence": "已完成"
                    }],
                )),
                required_requirement_ids=("req-1",),
            )
        with self.assertRaises(QualityReviewError):
            parse_quality_report(
                json.dumps(report_payload(
                    passed=False, score=90, defects=[],
                    requirement_checks=[{
                        "requirement_id": "req-1", "status": "PASS", "evidence": "已完成"
                    }],
                )),
                required_requirement_ids=("req-1",),
            )

    def test_requires_exact_requirement_ids_and_all_preservation_codes(self):
        invalid_payloads = []
        missing = report_payload()
        missing["requirement_checks"] = []
        invalid_payloads.append(missing)
        duplicate = report_payload()
        duplicate["requirement_checks"] *= 2
        invalid_payloads.append(duplicate)
        unknown = report_payload()
        unknown["requirement_checks"][0]["requirement_id"] = "req-unknown"
        invalid_payloads.append(unknown)
        missing_preservation = report_payload()
        missing_preservation["preservation_checks"] = missing_preservation["preservation_checks"][:-1]
        invalid_payloads.append(missing_preservation)
        duplicate_preservation = report_payload()
        duplicate_preservation["preservation_checks"][3]["code"] = "PRODUCT_STRUCTURE"
        invalid_payloads.append(duplicate_preservation)

        for payload in invalid_payloads:
            with self.subTest(payload=payload), self.assertRaises(QualityReviewError):
                parse_quality_report(
                    json.dumps(payload), required_requirement_ids=("req-1",)
                )

    def test_partial_or_preservation_failure_blocks_even_with_high_score(self):
        partial = report_payload(
            passed=False,
            score=96,
            defects=[],
            requirement_checks=[{
                "requirement_id": "req-1", "status": "PARTIAL", "evidence": "只完成一部分"
            }],
        )
        report = parse_quality_report(
            json.dumps(partial), required_requirement_ids=("req-1",)
        )
        self.assertFalse(report.passed)
        preservation = report_payload(
            passed=False,
            score=96,
            defects=[],
            requirement_checks=[{
                "requirement_id": "req-1", "status": "PASS", "evidence": "已完成"
            }],
        )
        preservation["preservation_checks"][2] = {
            "code": "COLOR_MATERIAL", "status": "FAIL", "evidence": "商品颜色偏移"
        }
        self.assertFalse(parse_quality_report(
            json.dumps(preservation), required_requirement_ids=("req-1",)
        ).passed)
        for payload in (partial, preservation):
            payload["passed"] = True
            with self.assertRaises(QualityReviewError):
                parse_quality_report(
                    json.dumps(payload), required_requirement_ids=("req-1",)
                )


class ImageQualityReviewerTests(unittest.TestCase):
    def request(self):
        return QualityReviewRequest(
            source=InlineImage(b"source", "image/png"),
            candidate=InlineImage(b"candidate", "image/png"),
            user_request="生成淘宝商品主图",
            generation_prompt="白色背景，保留商品结构",
            request_brief={
                "required_changes": [{"id": "req-1"}],
                "preserve_rules": [],
                "forbidden_changes": [],
                "aspect_ratio": "1:1",
            },
        )

    def test_sends_two_images_without_tools_and_preserves_request_id(self):
        provider = RecordingAgentProvider(
            AgentCompletion(
                json.dumps(report_payload(
                    passed=True,
                    score=95,
                    defects=[],
                    summary="可发布",
                    requirement_checks=[{
                        "requirement_id": "req-1", "status": "PASS", "evidence": "要求已完成"
                    }],
                )),
                provider_request_id="review-request-1",
            )
        )

        result = ImageQualityReviewer(provider).review(self.request())

        self.assertTrue(result.report.passed)
        self.assertEqual(result.provider_request_id, "review-request-1")
        self.assertEqual(len(provider.requests), 1)
        provider_request = provider.requests[0]
        self.assertEqual(provider_request.tools, ())
        self.assertEqual([message.role for message in provider_request.messages], ["system", "user"])
        self.assertEqual(provider_request.messages[1].images, (self.request().source, self.request().candidate))
        self.assertIn("生成淘宝商品主图", provider_request.messages[1].content)
        self.assertIn("白色背景，保留商品结构", provider_request.messages[1].content)
        protocol = provider_request.messages[0].content
        for field in (
            "passed", "score", "requirement_checks", "preservation_checks", "defects",
            "summary", "requirement_id", "status", "code", "severity", "region",
            "evidence", "repair_instruction",
        ):
            self.assertIn(field, protocol)
        for code in ALLOWED_DEFECT_CODES:
            self.assertIn(code, protocol)
        self.assertIn("85", protocol)
        self.assertIn("CRITICAL", protocol)

    def test_identical_hero_candidate_cannot_pass_with_a_high_model_score(self):
        request = self.request()
        request = replace(request, candidate=request.source, request_brief={
            "required_changes": [{"id": "hero-layout"}, {"id": "hero-claims"}],
        })
        provider = RecordingAgentProvider(AgentCompletion(json.dumps(report_payload(
            passed=True, score=99, defects=[], summary="可发布",
            requirement_checks=[
                {"requirement_id": item, "status": "PASS", "evidence": "模型误判通过"}
                for item in ("hero-layout", "hero-claims")
            ],
        ))))
        report = ImageQualityReviewer(provider).review(request).report
        self.assertFalse(report.passed)
        self.assertEqual(report.requirement_checks[0].status, "FAIL")
        self.assertIn("相同", report.requirement_checks[0].evidence)

    def test_visually_copied_style_reference_is_rejected_after_resizing_and_reencoding(self):
        reference = Image.new("RGB", (180, 240), "#ddd6c4")
        draw = ImageDraw.Draw(reference)
        draw.rectangle((12, 25, 168, 65), fill="#376b94")
        draw.ellipse((45, 75, 138, 198), fill="#a85453")
        source_bytes, resized_bytes = io.BytesIO(), io.BytesIO()
        reference.save(source_bytes, "PNG")
        reference.resize((144, 192)).save(resized_bytes, "JPEG", quality=80)
        request = replace(self.request(),
                          style_reference=InlineImage(source_bytes.getvalue(), "image/png"),
                          candidate=InlineImage(resized_bytes.getvalue(), "image/jpeg"),
                          request_brief={"required_changes": [{"id": "style-reference"}]})
        provider = RecordingAgentProvider(AgentCompletion(json.dumps(report_payload(
            passed=True, score=99, defects=[], summary="可发布",
            requirement_checks=[{"requirement_id": "style-reference", "status": "PASS", "evidence": "模型误判通过"}],
        ))))
        report = ImageQualityReviewer(provider).review(request).report
        self.assertFalse(report.passed)
        self.assertEqual(report.requirement_checks[0].status, "FAIL")

        draw.rectangle((20, 60, 160, 232), fill="#4a7746")
        changed = io.BytesIO()
        reference.save(changed, "PNG")
        distinct = replace(request, candidate=InlineImage(changed.getvalue(), "image/png"))
        self.assertTrue(ImageQualityReviewer(provider).review(distinct).report.passed)

    def test_rejects_tool_calls_and_invalid_json(self):
        tool_provider = RecordingAgentProvider(
            AgentCompletion(
                "{}",
                tool_calls=(AgentToolCall("bad", "generate_product_image", {}),),
            )
        )
        with self.assertRaises(QualityReviewError):
            ImageQualityReviewer(tool_provider).review(self.request())

        invalid_provider = RecordingAgentProvider(AgentCompletion("not-json"))
        with self.assertRaises(QualityReviewError):
            ImageQualityReviewer(invalid_provider).review(self.request())

    def test_unexpected_provider_failure_logs_original_stack_without_credentials_or_images(self):
        class FailingProvider:
            def complete(self, request):
                try:
                    raise OSError("/local/private/source.png data:image/png;base64,SECRETIMAGE credential-test")
                except OSError as error:
                    raise ProviderError("PROVIDER_ERROR", "上游失败") from error

        with self.assertLogs("app.quality", level="ERROR") as captured:
            with self.assertRaisesRegex(QualityReviewError, "^视觉质检服务不可用$"):
                ImageQualityReviewer(FailingProvider()).review(self.request())
        log = "\n".join(captured.output)
        for detail in ("Traceback", "ProviderError", "OSError", "in complete"):
            self.assertIn(detail, log)
        for private in ("/local/private", "SECRETIMAGE", "credential-test"):
            self.assertNotIn(private, log)

    def test_test_reviewer_is_deterministic_and_offline(self):
        first = TestImageQualityReviewer().review(self.request())
        second = TestImageQualityReviewer().review(self.request())

        self.assertEqual(first, second)
        self.assertTrue(first.report.passed)
        self.assertEqual(first.report.score, 95)
        self.assertEqual(first.report.defects, ())


if __name__ == "__main__":
    unittest.main()
