from contextlib import asynccontextmanager
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from .agent.orchestrator import AgentOrchestrator
from .config import Settings
from .database import Database
from .designkit_suites import DesignKitSuites
from .domain import InvalidTransition, Role, Task, TaskService, TaskStatus, UnauthorizedReview
from .generations import GenerationService, GenerationWorker
from .prompt_policy import ImagePromptPolicy
from .media import MediaStore
from .learning import LearningService
from .providers.ark import ArkAgentProvider, ArkImageProvider
from .providers.base import AgentProvider, ImageProvider
from .providers.designkit import DesignKitProvider
from .providers.fake import TestAgentProvider, TestImageProvider
from .quality import ImageQualityReviewer, TestImageQualityReviewer
from .repositories import AgentRepository
from .routes import agent_router, generations_router, learning_router, media_router
from .routes.designkit import router as designkit_router
from .seed import REVIEW_ITEMS, build_skills


class SkillRunRequest(BaseModel):
    skill_id: str = Field(alias="skillId")
    creator_id: str = Field(alias="creatorId")
    title: str
    inputs: Dict[str, Any] = Field(default_factory=dict)


class TransitionRequest(BaseModel):
    target: TaskStatus


class AgentRequest(BaseModel):
    prompt: str
    creator_id: str = Field(alias="creatorId")


class VersionRequest(BaseModel):
    layers: List[Dict[str, Any]]


class ReviewRequest(BaseModel):
    task_id: str = Field(alias="taskId")
    actor_id: str = Field(alias="actorId")
    roles: List[Role]
    decision: str


def _task_payload(task: Task):
    return {
        "id": task.id,
        "skillId": task.skill_id,
        "creatorId": task.creator_id,
        "title": task.title,
        "status": task.status.value,
        "progress": task.progress,
        "createdAt": "2026-11-16T09:24:00+08:00",
    }


def _skill_payload(skill):
    return {
        "id": skill.id,
        "name": skill.name,
        "version": skill.version,
        "category": skill.category,
        "description": skill.description,
        "inputSchema": skill.input_schema,
        "outputSchema": skill.output_schema,
        "requiredCapabilities": list(skill.required_capabilities),
        "estimatedCost": skill.estimated_cost,
    }


def create_app(
    settings: Optional[Settings] = None,
    agent_provider: Optional[AgentProvider] = None,
    image_provider: Optional[ImageProvider] = None,
    quality_reviewer=None,
    designkit_provider=None,
) -> FastAPI:
    configured_settings = settings or Settings.from_env(Path(__file__).resolve().parents[3])
    database = Database(configured_settings.database_path)
    database.initialize()
    repository = AgentRepository(database)
    media_store = MediaStore(configured_settings, repository)
    designkit_suites = DesignKitSuites(
        repository, media_store, designkit_provider or DesignKitProvider(os.getenv("DESIGNKIT_OPENCLAW_AK", "")),
    )
    test_mode = os.environ.get("CREATION_ENGINE_TEST_MODE") == "1"
    resolved_agent_provider = agent_provider or (
        TestAgentProvider() if test_mode else ArkAgentProvider(configured_settings)
    )
    resolved_image_provider = image_provider or (
        TestImageProvider() if test_mode else ArkImageProvider(configured_settings)
    )
    learning_service = LearningService(repository)
    prompt_policy = ImagePromptPolicy(repository)
    resolved_quality_reviewer = quality_reviewer or (
        TestImageQualityReviewer()
        if test_mode or image_provider is not None
        else ImageQualityReviewer(ArkAgentProvider(configured_settings))
    )
    worker = GenerationWorker(
        repository,
        media_store,
        resolved_image_provider,
        resolved_quality_reviewer,
        prompt_policy,
        learning_service,
    )
    generation_service = GenerationService(repository, worker, configured_settings.image_model)
    orchestrator = AgentOrchestrator(
        settings=configured_settings,
        repository=repository,
        media_store=media_store,
        generation_service=generation_service,
        agent_provider=resolved_agent_provider,
        learning_service=learning_service,
    )

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        database.initialize()
        database.recover_interrupted_jobs()
        designkit_suites.recover()
        worker.start()
        application.state.agent_settings = configured_settings
        application.state.agent_repository = repository
        application.state.media_store = media_store
        application.state.designkit_suites = designkit_suites
        application.state.generation_worker = worker
        application.state.generation_service = generation_service
        application.state.agent_orchestrator = orchestrator
        application.state.learning_service = learning_service
        application.state.quality_reviewer = resolved_quality_reviewer
        try:
            yield
        finally:
            worker.shutdown()

    app = FastAPI(title="造物引擎 API", version="0.2.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    service = TaskService()
    skills = build_skills()
    skill_map = {skill.id: skill for skill in skills}
    versions: Dict[str, List[Dict[str, Any]]] = {}

    seed_task = service.create_task(
        skill_id="listing-images",
        creator_id="user-1",
        title="轻盈塑形内衣春季上新套图",
    )
    service.transition(seed_task.id, TaskStatus.QUEUED)
    service.transition(seed_task.id, TaskStatus.RUNNING)
    seed_task.progress = 72

    @app.get("/health")
    def health():
        return {"status": "ok"}

    # DEPRECATED: In-memory workbench prototype kept for compatibility tests.
    @app.get("/api/v1/skills", deprecated=True)
    def list_skills():
        return [_skill_payload(skill) for skill in skills]

    @app.get("/api/v1/dashboard", deprecated=True)
    def dashboard():
        return {
            "greeting": "早上好，林设计",
            "skills": [_skill_payload(skill) for skill in skills[:6]],
            "tasks": [_task_payload(task) for task in service.list_tasks()],
            "reviews": list(REVIEW_ITEMS),
            "summary": {
                "created": 18,
                "running": 6,
                "completed": 11,
                "pendingReview": 4,
            },
        }

    @app.post("/api/v1/skill-runs", status_code=status.HTTP_201_CREATED, deprecated=True)
    def create_skill_run(payload: SkillRunRequest):
        if payload.skill_id not in skill_map:
            raise HTTPException(status_code=404, detail="Skill不存在")
        task = service.create_task(
            skill_id=payload.skill_id,
            creator_id=payload.creator_id,
            title=payload.title,
        )
        service.transition(task.id, TaskStatus.QUEUED)
        return _task_payload(task)

    @app.post("/api/v1/tasks/{task_id}/transitions", deprecated=True)
    def transition_task(task_id: str, payload: TransitionRequest):
        try:
            return _task_payload(service.transition(task_id, payload.target))
        except KeyError:
            raise HTTPException(status_code=404, detail="任务不存在")
        except InvalidTransition as error:
            raise HTTPException(status_code=409, detail=str(error))

    @app.post("/api/v1/agent/runs", deprecated=True)
    def create_agent_plan(payload: AgentRequest):
        prompt = payload.prompt.lower()
        if "视频" in prompt:
            skill_id = "commerce-video"
        elif "sku" in prompt or "变体" in prompt:
            skill_id = "sku-variants"
        elif "详情" in prompt or "a+" in prompt:
            skill_id = "a-plus-detail"
        else:
            skill_id = "listing-images"
        return {
            "skillId": skill_id,
            "skillName": skill_map[skill_id].name,
            "steps": ["分析需求", "生成候选", "人工审核"],
            "estimatedCost": skill_map[skill_id].estimated_cost,
        }

    @app.post("/api/v1/designs/{design_id}/versions", status_code=status.HTTP_201_CREATED, deprecated=True)
    def create_design_version(design_id: str, payload: VersionRequest):
        design_versions = versions.setdefault(design_id, [])
        version = {
            "designId": design_id,
            "version": len(design_versions) + 1,
            "layers": payload.layers,
        }
        design_versions.append(version)
        return version

    @app.post("/api/v1/reviews", deprecated=True)
    def review(payload: ReviewRequest):
        if payload.decision != "APPROVE":
            raise HTTPException(status_code=400, detail="首版仅支持批准动作")
        try:
            return _task_payload(
                service.approve(payload.task_id, payload.actor_id, payload.roles)
            )
        except KeyError:
            raise HTTPException(status_code=404, detail="任务不存在")
        except UnauthorizedReview as error:
            raise HTTPException(status_code=403, detail=str(error))
        except InvalidTransition as error:
            raise HTTPException(status_code=409, detail=str(error))

    app.include_router(agent_router)
    app.include_router(generations_router)
    app.include_router(media_router)
    app.include_router(learning_router)
    app.include_router(designkit_router)
    return app


app = create_app()

