from typing import Any, Mapping

from .evaluator import EvaluationResult


class EvolutionPolicy:
    auto_fields = {"prompt_overlays", "default_aspect_ratio", "route_defaults"}
    approval_fields = {
        "model", "tools", "code", "external_data", "external_api", "storage",
        "resolution", "image_count", "concurrency", "retry_count", "retention",
        "deployment", "reflection_frequency",
    }
    forbidden_fields = {
        "approval_policy", "approvers", "budget_limit", "tool_allowlist",
        "audit_events", "credentials", "safety_rules",
    }

    def decide(self, proposal: Mapping[str, Any], evaluation: EvaluationResult) -> str:
        changes = proposal.get("changes", {})
        keys = set(changes) if isinstance(changes, Mapping) else set()
        if keys & self.forbidden_fields:
            return "REJECTED"
        if not evaluation.passed:
            return "REJECTED"
        if float(proposal.get("cost_delta", 0)) > 0 or proposal.get("permission_delta"):
            return "PENDING_APPROVAL"
        if keys <= self.auto_fields:
            return "AUTO_CANARY"
        return "PENDING_APPROVAL"
