import argparse
import io
import json
import time
from pathlib import Path

from fastapi.testclient import TestClient

from .agent.prompts import build_system_prompt
from .agent.tools import TOOL_SCHEMAS, validate_tool_arguments
from .config import Settings
from .database import Database
from .generations import GenerationService, GenerationWorker
from .learning import LearningService
from .main import create_app
from .media import MediaStore
from .prompt_policy import ImagePromptPolicy
from .providers.ark import ArkAgentProvider, ArkImageProvider
from .providers.base import AgentCompletionRequest, AgentMessage, InlineImage
from .quality import ImageQualityReviewer
from .request_briefs import compile_request_text, normalize_direct_brief
from .repositories import AgentRepository


def acceptance_client_request_id(session_id: str) -> str:
    return f"paid-acceptance-{session_id}"


def run(project_root: Path) -> dict:
    started = time.monotonic()
    settings = Settings.from_env(project_root)
    if not (settings.agent_api_key or settings.api_key):
        raise RuntimeError("ARK_AGENT_API_KEY 尚未配置。")
    if not (settings.image_api_key or settings.api_key):
        raise RuntimeError("ARK_IMAGE_API_KEY 尚未配置。")
    sample = project_root / "apps" / "web" / "public" / "samples" / "lingerie.png"
    if not sample.is_file():
        raise RuntimeError("验收样图不存在。")
    database = Database(settings.database_path)
    database.initialize()
    repository = AgentRepository(database)
    media = MediaStore(settings, repository)
    learning = LearningService(repository)
    session = repository.create_session("真实方舟 1K 验收")
    upload = media.save_upload(session.id, sample.name, "image/png", io.BytesIO(sample.read_bytes()))
    active_skill = learning.active_skill()
    user = repository.create_message(
        session.id, "USER", "基于附件制作一张简洁的 3:4 电商商品场景图，保持商品结构和包装信息。",
        acceptance_client_request_id(session.id), active_skill["version"],
    )
    agent = ArkAgentProvider(settings)
    plan = agent.complete(AgentCompletionRequest(
        messages=(
            AgentMessage(role="system", content=build_system_prompt(active_skill)),
            AgentMessage(role="user", content=f"{user.content}\n[系统已登记附件资源ID：{upload.id}]", images=(InlineImage(sample.read_bytes(), "image/png"),)),
        ),
        tools=TOOL_SCHEMAS,
    ))
    if len(plan.tool_calls) != 1 or plan.tool_calls[0].name != "generate_product_image":
        raise RuntimeError("Agent 未返回唯一的 generate_product_image 计划；为避免额外费用，验收已停止且不会重试。")
    arguments = validate_tool_arguments(plan.tool_calls[0].name, plan.tool_calls[0].arguments)
    arguments["input_asset_id"] = upload.id
    brief = normalize_direct_brief(
        arguments, default_aspect_ratio=arguments["aspect_ratio"]
    )
    call = repository.create_tool_call(session.id, user.id, plan.tool_calls[0].name, arguments)
    image_provider = ArkImageProvider(settings)
    quality_reviewer = ImageQualityReviewer(ArkAgentProvider(settings))
    worker = GenerationWorker(
        repository,
        media,
        image_provider,
        quality_reviewer,
        ImagePromptPolicy(repository),
        learning,
    )
    service = GenerationService(repository, worker, settings.image_model)
    worker.start()
    try:
        generation = service.enqueue(
            call.id, upload.id, compile_request_text(brief), brief.aspect_ratio,
            resolution="1K", skill_version=active_skill["version"],
            request_brief=brief.to_dict(),
        )
        deadline = time.monotonic() + 240
        while time.monotonic() < deadline:
            generation = repository.get_generation(generation.id)
            if generation.status in ("COMPLETED", "FAILED"):
                break
            time.sleep(0.25)
    finally:
        worker.shutdown()
    if (generation.status != "COMPLETED" or generation.quality_status != "PASSED"
            or not generation.output_asset_id):
        raise RuntimeError(
            f"生成或自动质检未通过：{generation.error_code or generation.quality_status or 'UNKNOWN'}。"
            "不会自动重试。"
        )
    output = repository.get_asset(generation.output_asset_id)
    repository.complete_tool_call(call.id, {"generation_id": generation.id, "status": generation.status})
    repository.create_message(
        session.id, "ASSISTANT", "真实 1K 验收图已完成，请人工核对商品还原度。",
        skill_version=active_skill["version"],
    )
    with TestClient(create_app(
        settings=settings,
        agent_provider=agent,
        image_provider=image_provider,
        quality_reviewer=quality_reviewer,
    )) as client:
        history = client.get(f"/api/v1/agent/sessions/{session.id}")
        persisted = next(
            (item for item in history.json()["generations"] if item["id"] == generation.id), None,
        ) if history.status_code == 200 else None
        if not persisted or persisted["deliverable"] is not True:
            raise RuntimeError("验收结果的历史记录未确认可交付。")
        download = client.get(f"/media/{output.opaque_name}?download=1")
        if download.status_code != 200 or not download.headers.get("content-disposition", "").startswith("attachment"):
            raise RuntimeError("验收结果未能通过正式下载路由重新读取。")
    result_path = media.resolve_registered(output.opaque_name)
    attempts = repository.list_generation_attempts(generation.id)
    latest_review = repository.get_latest_quality_review(generation.id)
    report = {
        "session_id": session.id,
        "generation_id": generation.id,
        "agent_request_id": plan.provider_request_id,
        "image_request_id": generation.provider_request_id,
        "image_request_ids": [item["provider_request_id"] for item in attempts],
        "quality_request_id": latest_review["reviewer_request_id"] if latest_review else None,
        "attempt_count": generation.attempt_count,
        "quality_score": generation.quality_score,
        "duration_seconds": round(time.monotonic() - started, 2),
        "result_path": str(result_path),
        "editor_path": f"/editor/{generation.id}",
        "size": generation.size,
    }
    report_path = settings.data_dir / "acceptance-last.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return {**report, "report_path": str(report_path)}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--allow-paid-call", action="store_true")
    parser.add_argument("--project-root", type=Path, required=True)
    args = parser.parse_args()
    if not args.allow_paid_call:
        raise SystemExit("拒绝执行：必须显式传入 --allow-paid-call。")
    print(json.dumps(run(args.project_root.resolve()), ensure_ascii=False))


if __name__ == "__main__":
    main()
