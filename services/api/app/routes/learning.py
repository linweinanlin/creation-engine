from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field


router = APIRouter(prefix="/api/v1/learning")


class MemoryUpdate(BaseModel):
    value: Any = None
    enabled: Optional[bool] = None


class RejectRequest(BaseModel):
    reason: str


class RollbackRequest(BaseModel):
    target_version: str

    class Config:
        alias_generator = lambda value: value.split("_")[0] + "".join(part.title() for part in value.split("_")[1:])
        populate_by_name = True


class CanaryMetrics(BaseModel):
    success_rate: float = Field(ge=0, le=1, allow_inf_nan=False)
    critical_failure_rate: float = Field(ge=0, le=1, allow_inf_nan=False)
    cost_estimate: float = Field(ge=0, allow_inf_nan=False)


class CanaryCompletionRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    skill_version_id: str = Field(alias="skillVersionId", min_length=1)
    metrics: CanaryMetrics


def _memory(item: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": item["id"], "scope": item["scope"], "key": item["key"],
        "value": item["value"], "sourceType": item["source_type"],
        "sourceMessageId": item["source_message_id"], "confidence": item["confidence"],
        "enabled": item["enabled"], "createdAt": item["created_at"], "updatedAt": item["updated_at"],
    }


def _skill(item: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": item["id"], "skillName": item["skill_name"], "version": item["version"],
        "status": item["status"], "config": item["config"],
        "parentVersionId": item["parent_version_id"], "riskLevel": item["risk_level"],
        "createdAt": item["created_at"], "activatedAt": item["activated_at"],
    }


def _proposal(repository, item: Dict[str, Any]) -> Dict[str, Any]:
    candidate = repository.get_skill_version(item["skill_version_id"])
    baseline = repository.get_skill_version(candidate["parent_version_id"])
    evaluation = next(
        (entry for entry in repository.list_evaluations() if entry["skill_version_id"] == candidate["id"]),
        None,
    )
    return {
        "id": item["id"], "skillVersionId": item["skill_version_id"],
        "summary": item["summary"], "changes": item["changes"], "evidence": item["evidence"],
        "costDelta": item["cost_delta"], "permissionDelta": item["permission_delta"],
        "approvalRequired": item["approval_required"], "decision": item["decision"],
        "createdAt": item["created_at"], "decidedAt": item["decided_at"],
        "skillVersion": _skill(candidate), "baselineConfig": baseline["config"],
        "evaluation": {"metrics": evaluation["metrics"], "passed": evaluation["passed"]} if evaluation else None,
    }


def _audit(item: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": item["id"], "eventType": item["event_type"], "actorType": item["actor_type"],
        "actorId": item["actor_id"], "targetType": item["target_type"],
        "targetId": item["target_id"], "payload": item["payload"], "createdAt": item["created_at"],
    }


@router.get("/memories")
def list_memories(request: Request):
    return [_memory(item) for item in request.app.state.learning_service.list_memories()]


@router.patch("/memories/{memory_id}")
def update_memory(memory_id: str, payload: MemoryUpdate, request: Request):
    try:
        item = request.app.state.learning_service.update_memory(
            memory_id, value=payload.value, enabled=payload.enabled, actor_id="local-user"
        )
        return _memory(item)
    except KeyError:
        raise HTTPException(404, "记忆不存在")
    except ValueError as error:
        raise HTTPException(422, str(error))


@router.delete("/memories/{memory_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_memory(memory_id: str, request: Request):
    try:
        request.app.state.learning_service.delete_memory(memory_id, actor_id="local-user")
    except KeyError:
        raise HTTPException(404, "记忆不存在")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/proposals")
def list_proposals(request: Request):
    repository = request.app.state.agent_repository
    return [_proposal(repository, item) for item in repository.list_improvement_proposals()]


@router.post("/proposals/{proposal_id}/approve")
def approve_proposal(proposal_id: str, request: Request):
    try:
        return _skill(request.app.state.learning_service.approve(proposal_id, actor_id="local-user"))
    except KeyError:
        raise HTTPException(404, "提案不存在")
    except ValueError as error:
        raise HTTPException(409, str(error))


@router.post("/proposals/{proposal_id}/reject")
def reject_proposal(proposal_id: str, payload: RejectRequest, request: Request):
    try:
        item = request.app.state.learning_service.reject(
            proposal_id, payload.reason, actor_id="local-user"
        )
        return _proposal(request.app.state.agent_repository, item)
    except KeyError:
        raise HTTPException(404, "提案不存在")
    except ValueError as error:
        raise HTTPException(409, str(error))


@router.get("/skills/{skill_name}/versions")
def list_versions(skill_name: str, request: Request):
    return [_skill(item) for item in request.app.state.agent_repository.list_skill_versions(skill_name)]


@router.post("/skills/{skill_name}/canary/complete")
def complete_canary(skill_name: str, payload: CanaryCompletionRequest, request: Request):
    try:
        return _skill(request.app.state.learning_service.complete_canary(
            payload.skill_version_id, payload.metrics.model_dump(), skill_name=skill_name,
        ))
    except KeyError:
        raise HTTPException(404, "技能版本不存在")
    except ValueError as error:
        raise HTTPException(409, str(error))


@router.post("/skills/{skill_name}/rollback")
def rollback_skill(skill_name: str, payload: RollbackRequest, request: Request):
    try:
        return _skill(request.app.state.learning_service.rollback(
            skill_name, payload.target_version, actor_id="local-user"
        ))
    except KeyError:
        raise HTTPException(404, "技能版本不存在")
    except ValueError as error:
        raise HTTPException(409, str(error))


@router.get("/audit")
def list_audit(request: Request):
    return [_audit(item) for item in request.app.state.agent_repository.list_audit_events()]
