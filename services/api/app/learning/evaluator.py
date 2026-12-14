from dataclasses import dataclass
from typing import Any, Dict, Mapping, Sequence


@dataclass(frozen=True)
class EvaluationResult:
    metrics: Dict[str, float]
    passed: bool
    dataset_version: str = "fixed-v1"


class SkillEvaluator:
    _ratios = {"1:1", "3:4", "4:3", "16:9", "9:16"}

    def evaluate(
        self,
        candidate: Mapping[str, Any],
        baseline: Mapping[str, Any],
        dataset: Sequence[Mapping[str, Any]],
    ) -> EvaluationResult:
        overlays = candidate.get("prompt_overlays", baseline.get("prompt_overlays", []))
        ratio = candidate.get("default_aspect_ratio", baseline.get("default_aspect_ratio", "1:1"))
        routes = candidate.get("route_defaults", baseline.get("route_defaults", {}))
        invariant_passed = (
            isinstance(overlays, list)
            and all(isinstance(item, str) and 0 < len(item) <= 500 for item in overlays)
            and ratio in self._ratios
            and isinstance(routes, dict)
            and not bool(candidate.get("force_regression"))
        )
        cases = max(1, len(dataset))
        metrics = {
            "success_rate": 1.0 if invariant_passed else 0.0,
            "critical_failure_rate": 0.0 if invariant_passed else 1.0,
            "cost_estimate": 1.0,
            "cases": float(cases),
        }
        return EvaluationResult(metrics=metrics, passed=invariant_passed)
