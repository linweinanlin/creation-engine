from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Iterable, Mapping, Protocol, Sequence, Tuple
from uuid import uuid4


class TaskStatus(str, Enum):
    DRAFT = "DRAFT"
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    FAILED = "FAILED"
    CANCELED = "CANCELED"


class Role(str, Enum):
    ADMIN = "ADMIN"
    CREATOR = "CREATOR"
    REVIEWER = "REVIEWER"
    VIEWER = "VIEWER"


class ArtifactKind(str, Enum):
    IMAGE = "IMAGE"
    VIDEO = "VIDEO"
    DOCUMENT = "DOCUMENT"


class InvalidTransition(ValueError):
    pass


class UnauthorizedReview(PermissionError):
    pass


class RetryableProviderError(RuntimeError):
    pass


@dataclass(frozen=True)
class SkillManifest:
    id: str
    name: str
    version: str
    category: str
    input_schema: Mapping[str, Any]
    output_schema: Mapping[str, Any]
    required_capabilities: Tuple[str, ...]
    description: str = ""
    estimated_cost: float = 0.0

    def __post_init__(self) -> None:
        if not self.id.strip() or not self.name.strip() or not self.version.strip():
            raise ValueError("skill id, name and version are required")
        if self.input_schema.get("type") != "object":
            raise ValueError("input_schema must describe an object")


@dataclass(frozen=True)
class ArtifactInput:
    kind: ArtifactKind
    uri: str
    provider: str
    model: str
    external_task_id: str

    def __post_init__(self) -> None:
        if not self.uri.strip():
            raise ValueError("artifact uri is required")
        if self.kind is ArtifactKind.VIDEO and not all(
            value.strip()
            for value in (self.provider, self.model, self.external_task_id)
        ):
            raise ValueError("video artifacts require cloud provider provenance")


@dataclass(frozen=True)
class Artifact:
    id: str
    task_id: str
    kind: ArtifactKind
    uri: str
    provider: str
    model: str
    external_task_id: str


@dataclass
class Task:
    id: str
    skill_id: str
    creator_id: str
    title: str
    status: TaskStatus = TaskStatus.DRAFT
    progress: int = 0


@dataclass(frozen=True)
class ProviderResult:
    provider: str
    external_task_id: str
    uri: str
    model: str = ""


class Provider(Protocol):
    name: str

    def execute(self, capability: str, request: Mapping[str, Any]) -> ProviderResult:
        ...


class ProviderRouter:
    def __init__(
        self,
        routes: Mapping[str, Sequence[str]],
        providers: Mapping[str, Provider],
    ) -> None:
        self._routes = {key: tuple(value) for key, value in routes.items()}
        self._providers = dict(providers)

    def execute(self, capability: str, request: Mapping[str, Any]) -> ProviderResult:
        provider_names = self._routes.get(capability, ())
        if not provider_names:
            raise ValueError(f"no provider route for {capability}")

        last_error = None
        for provider_name in provider_names:
            provider = self._providers[provider_name]
            try:
                return provider.execute(capability, request)
            except RetryableProviderError as error:
                last_error = error
        raise last_error or RuntimeError("provider route failed")


class TaskService:
    _TRANSITIONS = {
        TaskStatus.DRAFT: {TaskStatus.QUEUED, TaskStatus.CANCELED},
        TaskStatus.QUEUED: {TaskStatus.RUNNING, TaskStatus.FAILED, TaskStatus.CANCELED},
        TaskStatus.RUNNING: {
            TaskStatus.NEEDS_REVIEW,
            TaskStatus.FAILED,
            TaskStatus.CANCELED,
        },
        TaskStatus.NEEDS_REVIEW: {
            TaskStatus.APPROVED,
            TaskStatus.REJECTED,
            TaskStatus.RUNNING,
        },
        TaskStatus.REJECTED: {TaskStatus.RUNNING, TaskStatus.CANCELED},
        TaskStatus.FAILED: {TaskStatus.QUEUED, TaskStatus.CANCELED},
        TaskStatus.APPROVED: set(),
        TaskStatus.CANCELED: set(),
    }

    def __init__(self) -> None:
        self._tasks: Dict[str, Task] = {}
        self._artifacts: Dict[str, list[Artifact]] = {}
        self._artifact_keys: Dict[tuple[str, str], Artifact] = {}

    def create_task(self, skill_id: str, creator_id: str, title: str) -> Task:
        if not all(value.strip() for value in (skill_id, creator_id, title)):
            raise ValueError("skill_id, creator_id and title are required")
        task = Task(
            id=str(uuid4()),
            skill_id=skill_id,
            creator_id=creator_id,
            title=title,
        )
        self._tasks[task.id] = task
        self._artifacts[task.id] = []
        return task

    def get_task(self, task_id: str) -> Task:
        return self._tasks[task_id]

    def list_tasks(self) -> Iterable[Task]:
        return tuple(self._tasks.values())

    def transition(self, task_id: str, target: TaskStatus) -> Task:
        task = self.get_task(task_id)
        if target not in self._TRANSITIONS[task.status]:
            raise InvalidTransition(f"cannot transition {task.status} to {target}")
        task.status = target
        if target is TaskStatus.QUEUED:
            task.progress = 5
        elif target is TaskStatus.RUNNING:
            task.progress = max(task.progress, 35)
        elif target is TaskStatus.NEEDS_REVIEW:
            task.progress = 100
        return task

    def record_artifact(self, task_id: str, payload: ArtifactInput) -> Artifact:
        self.get_task(task_id)
        key = (payload.provider, payload.external_task_id)
        existing = self._artifact_keys.get(key)
        if existing:
            return existing
        artifact = Artifact(
            id=str(uuid4()),
            task_id=task_id,
            kind=payload.kind,
            uri=payload.uri,
            provider=payload.provider,
            model=payload.model,
            external_task_id=payload.external_task_id,
        )
        self._artifact_keys[key] = artifact
        self._artifacts[task_id].append(artifact)
        return artifact

    def list_artifacts(self, task_id: str) -> Tuple[Artifact, ...]:
        self.get_task(task_id)
        return tuple(self._artifacts[task_id])

    def approve(self, task_id: str, actor_id: str, roles: Sequence[Role]) -> Task:
        task = self.get_task(task_id)
        role_set = set(roles)
        if Role.REVIEWER not in role_set and Role.ADMIN not in role_set:
            raise UnauthorizedReview("reviewer role is required")
        if task.creator_id == actor_id and Role.REVIEWER not in role_set:
            raise UnauthorizedReview("creator cannot approve own task")
        return self.transition(task_id, TaskStatus.APPROVED)
