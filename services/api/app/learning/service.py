import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from ..repositories import AgentRepository
from ..prompt_policy import DEFECT_GUIDANCE, REQUIREMENT_GUIDANCE
from ..quality import QualityReport
from ..request_briefs import RequestBrief, request_brief_from_mapping, requested_aspect_ratio
from .evaluator import SkillEvaluator
from .policy import EvolutionPolicy


_FUTURE = r"(?:以后|今后|往后|从今以后)\s*"
_RATIO_PREFERENCE = re.compile(
    rf"{_FUTURE}(?:都|默认|一律)?\s*(?:把)?\s*(?:图片(?:的)?|画面(?:的)?)?\s*"
    r"(?:比例)?\s*(?:设为|设置为|固定为|用|使用|采用|保持)\s*\d+\s*[:：]\s*\d+(?:\s*(?:的)?比例)?"
)
_PEOPLE_PREFERENCE = re.compile(rf"(?:{_FUTURE}(?:都|默认|一律)?\s*)?(?:请\s*)?(?:不要|不得|禁止)\s*出现\s*人物")
_SENSITIVE_TEXT = re.compile(
    r"密码|口令|账号|账户|帐户|密钥|秘钥|私钥|财务|银行卡|身份证|访问令牌"
    r"|(?<![a-z])(?:key|password|passwd|passphrase|secret|account|finance|financial|token|credential)s?(?![a-z])"
    r"|\bbearer\s+\S+|\b(?:sk|ak)-[a-z0-9_-]{12,}",
    re.IGNORECASE,
)


def _is_sensitive(*values: Any) -> bool:
    text = unicodedata.normalize("NFKC", json.dumps(values, ensure_ascii=False, default=str))
    # Match compound names such as privateKey and tokenValue as separate words.
    split_names = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    return bool(_SENSITIVE_TEXT.search(text) or _SENSITIVE_TEXT.search(split_names))


def _safe_quality_evidence(evidence: str) -> str:
    return "已隐藏含敏感信息的证据" if _is_sensitive(evidence) else evidence


def _explicit_preferences(content: str) -> Dict[str, str]:
    if not isinstance(content, str):
        return {}
    preferences: Dict[str, str] = {}
    ratios = set()
    for sentence in re.split(r"[。；;！!\r\n]+", content):
        clauses = re.split(r"\s*[，,]\s*", sentence.strip(), maxsplit=1)
        has_people_preference = len(clauses) == 2 and _PEOPLE_PREFERENCE.fullmatch(clauses[1])
        if _RATIO_PREFERENCE.fullmatch(clauses[0]) and (len(clauses) == 1 or has_people_preference):
            ratio = requested_aspect_ratio(clauses[0])
            if ratio is not None:
                ratios.add(ratio)
                if has_people_preference:
                    preferences["people"] = "never"
        if len(clauses) == 1 and _PEOPLE_PREFERENCE.fullmatch(clauses[0]):
            preferences["people"] = "never"
    if len(ratios) == 1:
        preferences["aspect_ratio"] = ratios.pop()
    return preferences


class LearningService:
    skill_name = "product-image-agent"

    def __init__(
        self,
        repository: AgentRepository,
        evaluator: Optional[SkillEvaluator] = None,
        policy: Optional[EvolutionPolicy] = None,
    ):
        self.repository = repository
        self.evaluator = evaluator or SkillEvaluator()
        self.policy = policy or EvolutionPolicy()
        self._ensure_default_skill()

    def _ensure_default_skill(self) -> None:
        try:
            self.repository.get_active_skill(self.skill_name)
            return
        except KeyError:
            pass
        payload = json.loads(Path(__file__).with_name("default_skill.json").read_text(encoding="utf-8"))
        version = payload.pop("version")
        skill_name = payload.pop("skill_name")
        self.repository.create_skill_version(skill_name, version, "ACTIVE", payload, None, "LOW")

    def active_skill(self) -> Dict[str, Any]:
        item = self.repository.get_active_skill(self.skill_name)
        return {**item["config"], "version": item["version"], "id": item["id"]}

    def list_memories(self) -> List[Dict[str, Any]]:
        legacy = self.repository.list_memories()
        quality = [self._quality_memory_view(item) for item in self.repository.list_quality_defect_memories()]
        requirements = [
            self._requirement_memory_view(item)
            for item in self.repository.list_requirement_failure_memories()
        ]
        return legacy + quality + requirements

    def update_memory(
        self, memory_id: str, *, value: Any = None,
        enabled: Optional[bool] = None, actor_id: str = "local-user",
    ) -> Dict[str, Any]:
        if memory_id.startswith("quality:"):
            raw_id = memory_id.split(":", 1)[1]
            before = self.repository.get_quality_defect_memory(raw_id)
            updated = self.repository.update_quality_defect_memory(
                raw_id,
                enabled=before["enabled"] if enabled is None else enabled,
            )
            self.repository.append_audit(
                "MEMORY_UPDATED", "USER", actor_id, "QUALITY_MEMORY", raw_id,
                {"before": {"enabled": before["enabled"]},
                 "after": {"enabled": updated["enabled"]}},
            )
            return self._quality_memory_view(updated)
        if memory_id.startswith("requirement:"):
            raw_id = memory_id.split(":", 1)[1]
            before = self.repository.get_requirement_failure_memory(raw_id)
            updated = self.repository.update_requirement_failure_memory(
                raw_id,
                enabled=before["enabled"] if enabled is None else enabled,
            )
            self.repository.append_audit(
                "MEMORY_UPDATED", "USER", actor_id, "REQUIREMENT_MEMORY", raw_id,
                {"before": {"enabled": before["enabled"]},
                 "after": {"enabled": updated["enabled"]}},
            )
            return self._requirement_memory_view(updated)
        before = self.repository.get_memory(memory_id)
        if value is not None and _is_sensitive(before["key"], value):
            raise ValueError("记忆不能保存敏感信息")
        updated = self.repository.update_memory(memory_id, value=value, enabled=enabled)
        self.repository.append_audit(
            "MEMORY_UPDATED", "USER", actor_id, "MEMORY", memory_id,
            {"before": {"value": before["value"], "enabled": before["enabled"]},
             "after": {"value": updated["value"], "enabled": updated["enabled"]}},
        )
        return updated

    def delete_memory(self, memory_id: str, actor_id: str = "local-user") -> None:
        if memory_id.startswith("quality:"):
            raw_id = memory_id.split(":", 1)[1]
            before = self.repository.get_quality_defect_memory(raw_id)
            self.repository.delete_quality_defect_memory(raw_id)
            self.repository.append_audit(
                "MEMORY_DELETED", "USER", actor_id, "QUALITY_MEMORY", raw_id,
                {"scope": "quality", "key": before["defect_code"]},
            )
            return
        if memory_id.startswith("requirement:"):
            raw_id = memory_id.split(":", 1)[1]
            before = self.repository.get_requirement_failure_memory(raw_id)
            self.repository.delete_requirement_failure_memory(raw_id)
            self.repository.append_audit(
                "MEMORY_DELETED", "USER", actor_id, "REQUIREMENT_MEMORY", raw_id,
                {"scope": "requirement", "key": before["category"]},
            )
            return
        before = self.repository.get_memory(memory_id)
        self.repository.delete_memory(memory_id)
        self.repository.append_audit(
            "MEMORY_DELETED", "USER", actor_id, "MEMORY", memory_id,
            {"scope": before["scope"], "key": before["key"]},
        )

    def record_quality_failure(
        self, generation_id: str, report: QualityReport,
        actor_id: str = "quality-reviewer",
    ) -> None:
        generation = self.repository.get_generation(generation_id)
        for defect in report.defects:
            if defect.code not in DEFECT_GUIDANCE:
                continue
            memory = self.repository.upsert_quality_defect_memory(
                defect.code,
                DEFECT_GUIDANCE[defect.code],
                _safe_quality_evidence(defect.evidence),
                generation_id,
            )
            self.repository.append_audit(
                "QUALITY_DEFECT_RECORDED", "AGENT", actor_id,
                "QUALITY_MEMORY", memory["id"],
                {
                    "generation_id": generation_id,
                    "defect_code": defect.code,
                    "severity": defect.severity,
                    "score": report.score,
                },
            )
        if generation.request_brief is not None:
            self.record_requirement_failures(
                generation_id, generation.request_brief, report, actor_id=actor_id
            )

    def record_requirement_failures(
        self,
        generation_id: str,
        brief: Any,
        report: QualityReport,
        actor_id: str = "quality-reviewer",
    ) -> None:
        self.repository.get_generation(generation_id)
        canonical = (
            brief if isinstance(brief, RequestBrief) else request_brief_from_mapping(brief)
        )
        by_id = {item.id: item for item in canonical.required_changes}
        for check in report.requirement_checks:
            if check.status == "PASS":
                continue
            requirement = by_id.get(check.requirement_id)
            if requirement is None or requirement.category not in REQUIREMENT_GUIDANCE:
                raise ValueError("质检要求 ID 与请求合同不匹配")
            evidence = f"{check.status}：{requirement.category} 类要求未通过自动逐项验收"
            memory = self.repository.upsert_requirement_failure_memory(
                requirement.category,
                REQUIREMENT_GUIDANCE[requirement.category],
                evidence,
                generation_id,
            )
            self.repository.append_audit(
                "REQUIREMENT_FAILURE_RECORDED", "AGENT", actor_id,
                "REQUIREMENT_MEMORY", memory["id"],
                {
                    "generation_id": generation_id,
                    "category": requirement.category,
                    "status": check.status,
                    "score": report.score,
                },
            )

    def record_user_feedback(
        self, generation_id: str, defect_code: str, description: str,
        source_message_id: Optional[str], actor_id: str = "local-user",
    ) -> Dict[str, Any]:
        self.repository.get_generation(generation_id)
        if defect_code not in DEFECT_GUIDANCE:
            raise ValueError("缺陷代码不在白名单")
        evidence = description.strip() if isinstance(description, str) else ""
        if not 1 <= len(evidence) <= 500:
            raise ValueError("缺陷描述长度无效")
        memory = self.repository.upsert_quality_defect_memory(
            defect_code,
            DEFECT_GUIDANCE[defect_code],
            _safe_quality_evidence(evidence),
            generation_id,
            reenable=True,
        )
        self.repository.append_audit(
            "USER_DEFECT_REPORTED", "USER", actor_id,
            "QUALITY_MEMORY", memory["id"],
            {
                "generation_id": generation_id,
                "defect_code": defect_code,
                "source_message_id": source_message_id,
            },
        )
        return self._quality_memory_view(memory)

    @staticmethod
    def _quality_memory_view(item: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "id": f"quality:{item['id']}",
            "scope": "quality",
            "key": item["defect_code"],
            "value": {
                "defectCode": item["defect_code"],
                "occurrenceCount": item["occurrence_count"],
                "guidance": item["guidance"],
                "lastEvidence": item["last_evidence"],
                "lastGenerationId": item["last_generation_id"],
            },
            "source_type": "OBSERVED",
            "source_message_id": None,
            "confidence": 1.0,
            "enabled": item["enabled"],
            "created_at": item["first_seen_at"],
            "updated_at": item["last_seen_at"],
        }

    @staticmethod
    def _requirement_memory_view(item: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "id": f"requirement:{item['id']}",
            "scope": "requirement",
            "key": item["category"],
            "value": {
                "category": item["category"],
                "occurrenceCount": item["occurrence_count"],
                "guidance": item["guidance"],
                "lastEvidence": item["last_evidence"],
                "lastGenerationId": item["last_generation_id"],
            },
            "source_type": "OBSERVED",
            "source_message_id": None,
            "confidence": 1.0,
            "enabled": item["enabled"],
            "created_at": item["first_seen_at"],
            "updated_at": item["last_seen_at"],
        }

    def process_turn(self, turn_result: Any) -> None:
        user_message = getattr(turn_result, "user_message", None)
        source_message_id = getattr(user_message, "id", None)
        observations = getattr(turn_result, "learning_observations", ()) or ()
        if not observations and source_message_id:
            for key, value in _explicit_preferences(getattr(user_message, "content", "")).items():
                self._process_memory(
                    {"key": key, "value": value, "source_type": "EXPLICIT"}, source_message_id,
                )
        for observation in observations:
            if not isinstance(observation, dict):
                continue
            if observation.get("type") == "memory":
                self._process_memory(observation, source_message_id)
            elif observation.get("type") == "skill_proposal":
                evidence = observation.get("evidence")
                changes = observation.get("changes")
                if not isinstance(changes, dict) or not changes or not self._has_proposal_evidence(
                    evidence, getattr(user_message, "session_id", None)
                ):
                    continue
                self.propose_skill(
                    changes,
                    str(observation.get("summary", "智能体反思建议")),
                    evidence,
                    cost_delta=float(observation.get("cost_delta", 0)),
                    permission_delta=dict(observation.get("permission_delta", {})),
                )

    def _has_proposal_evidence(self, evidence: Any, session_id: Optional[str]) -> bool:
        if not session_id or not isinstance(evidence, list) or not evidence:
            return False
        for message_id in evidence:
            if not isinstance(message_id, str):
                return False
            try:
                message = self.repository.get_message(message_id)
            except KeyError:
                return False
            if message.session_id != session_id or message.role != "USER" or not _explicit_preferences(message.content):
                return False
        return True

    def _process_memory(self, observation: Dict[str, Any], source_message_id: Optional[str]) -> None:
        source_type = str(observation.get("source_type", "OBSERVED")).upper()
        if source_type not in ("EXPLICIT", "OBSERVED"):
            return
        key = str(observation.get("key", "")).strip()
        scope = str(observation.get("scope", "global"))
        value = observation.get("value")
        if not key or _is_sensitive(scope, key, value):
            return
        memory = self.repository.upsert_memory(
            scope, key, value,
            source_type, source_message_id, float(observation.get("confidence", 1 if source_type == "EXPLICIT" else 0.5)),
        )
        if source_type == "OBSERVED" and memory["source_type"] == "OBSERVED":
            memory = self.repository.update_memory(memory["id"], enabled=False)
        self.repository.append_audit(
            "MEMORY_CAPTURED", "AGENT", "learning-service", "MEMORY", memory["id"],
            {"source_type": source_type, "source_message_id": source_message_id},
        )

    def propose_skill(
        self, changes: Dict[str, Any], summary: str, evidence: Iterable[Any],
        *, cost_delta: float = 0, permission_delta: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        baseline = self.repository.get_active_skill(self.skill_name)
        candidate_config = {**baseline["config"], **dict(changes)}
        version = self._next_version()
        candidate = self.repository.create_skill_version(
            self.skill_name, version, "DRAFT", candidate_config, baseline["id"],
            "LOW" if set(changes) <= self.policy.auto_fields and cost_delta <= 0 and not permission_delta else "HIGH",
        )
        evaluation = self.evaluator.evaluate(candidate_config, baseline["config"], self._evaluation_dataset())
        self.repository.create_evaluation(
            candidate["id"], baseline["id"], evaluation.dataset_version,
            evaluation.metrics, evaluation.passed,
        )
        proposal_input = {
            "changes": changes,
            "cost_delta": cost_delta,
            "permission_delta": permission_delta or {},
        }
        decision = self.policy.decide(proposal_input, evaluation)
        next_status = {"AUTO_CANARY": "CANARY", "PENDING_APPROVAL": "PENDING_APPROVAL", "REJECTED": "RETIRED"}[decision]
        self.repository.set_skill_status(candidate["id"], next_status)
        proposal = self.repository.create_proposal(
            candidate["id"], summary, dict(changes), list(evidence), cost_delta,
            permission_delta or {}, decision == "PENDING_APPROVAL", decision,
        )
        self.repository.append_audit(
            "SKILL_PROPOSED", "AGENT", "learning-service", "PROPOSAL", proposal["id"],
            {"decision": decision, "skill_version": version},
        )
        return proposal

    def approve(self, proposal_id: str, actor_id: str = "local-user") -> Dict[str, Any]:
        _, candidate = self.repository.resolve_pending_proposal(proposal_id, actor_id=actor_id)
        return candidate

    def reject(self, proposal_id: str, reason: str, actor_id: str = "local-user") -> Dict[str, Any]:
        decided, _ = self.repository.resolve_pending_proposal(proposal_id, actor_id=actor_id, reject_reason=reason[:500])
        return decided

    def complete_canary(
        self, skill_version_id: str, metrics: Dict[str, float], *, skill_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        passed = (
            float(metrics.get("success_rate", 0)) == 1.0
            and float(metrics.get("critical_failure_rate", 1)) == 0.0
            and 0.0 <= float(metrics.get("cost_estimate", 2)) <= 1.0
        )
        return self.repository.finish_skill_canary(
            skill_name or self.skill_name, skill_version_id, passed=passed, metrics=metrics,
        )

    def rollback(self, skill_name: str, target_version: str, actor_id: str = "local-user") -> Dict[str, Any]:
        try:
            target = self.repository.get_skill_version(target_version)
            if target["skill_name"] != skill_name:
                raise KeyError(target_version)
        except KeyError:
            target = self.repository.get_skill_version_by_version(skill_name, target_version)
        return self.repository.restore_skill(target["id"], actor_id=actor_id)

    def _next_version(self) -> str:
        versions = self.repository.list_skill_versions(self.skill_name)
        return f"1.0.{len(versions)}"

    @staticmethod
    def _evaluation_dataset() -> List[Dict[str, Any]]:
        return [{"id": "fixed-white-background"}, {"id": "fixed-product-preservation"}]
