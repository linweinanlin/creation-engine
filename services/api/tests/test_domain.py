import unittest

from app.domain import (
    ArtifactInput,
    ArtifactKind,
    InvalidTransition,
    ProviderResult,
    ProviderRouter,
    RetryableProviderError,
    Role,
    SkillManifest,
    TaskService,
    TaskStatus,
    UnauthorizedReview,
)


class StubProvider:
    def __init__(self, name, result=None, error=None):
        self.name = name
        self.result = result
        self.error = error
        self.calls = []

    def execute(self, capability, request):
        self.calls.append((capability, request))
        if self.error:
            raise self.error
        return self.result


class DomainTests(unittest.TestCase):
    def test_skill_manifest_rejects_missing_version(self):
        with self.assertRaises(ValueError):
            SkillManifest(
                id="listing-images",
                name="商品套图",
                version="",
                category="image",
                input_schema={"type": "object"},
                output_schema={"type": "object"},
                required_capabilities=("image.generate",),
            )

    def test_invalid_transition_preserves_current_state(self):
        service = TaskService()
        task = service.create_task(
            skill_id="listing-images", creator_id="user-1", title="春季商品套图"
        )

        with self.assertRaises(InvalidTransition):
            service.transition(task.id, TaskStatus.APPROVED)

        self.assertEqual(TaskStatus.DRAFT, service.get_task(task.id).status)

    def test_retryable_primary_failure_uses_fallback_once(self):
        primary = StubProvider(
            "seedream", error=RetryableProviderError("temporary capacity")
        )
        fallback_result = ProviderResult(
            provider="wan", external_task_id="wan-42", uri="https://example.test/a.png"
        )
        fallback = StubProvider("wan", result=fallback_result)
        router = ProviderRouter(
            routes={"image.generate": ("seedream", "wan")},
            providers={"seedream": primary, "wan": fallback},
        )

        result = router.execute("image.generate", {"prompt": "白底商品图"})

        self.assertEqual("wan", result.provider)
        self.assertEqual(1, len(primary.calls))
        self.assertEqual(1, len(fallback.calls))

    def test_duplicate_provider_callback_creates_one_artifact(self):
        service = TaskService()
        task = service.create_task(
            skill_id="listing-images", creator_id="user-1", title="商品套图"
        )
        artifact = ArtifactInput(
            kind=ArtifactKind.IMAGE,
            uri="https://example.test/result.png",
            provider="seedream",
            model="seedream-image",
            external_task_id="external-9",
        )

        first = service.record_artifact(task.id, artifact)
        second = service.record_artifact(task.id, artifact)

        self.assertEqual(first.id, second.id)
        self.assertEqual(1, len(service.list_artifacts(task.id)))

    def test_creator_needs_reviewer_role_to_approve_own_task(self):
        service = TaskService()
        task = service.create_task(
            skill_id="listing-images", creator_id="user-1", title="商品套图"
        )
        service.transition(task.id, TaskStatus.QUEUED)
        service.transition(task.id, TaskStatus.RUNNING)
        service.transition(task.id, TaskStatus.NEEDS_REVIEW)

        with self.assertRaises(UnauthorizedReview):
            service.approve(task.id, actor_id="user-1", roles=(Role.CREATOR,))

        approved = service.approve(
            task.id, actor_id="user-1", roles=(Role.CREATOR, Role.REVIEWER)
        )
        self.assertEqual(TaskStatus.APPROVED, approved.status)

    def test_video_artifact_requires_cloud_provider_provenance(self):
        with self.assertRaises(ValueError):
            ArtifactInput(
                kind=ArtifactKind.VIDEO,
                uri="file:///static-pan.mp4",
                provider="",
                model="",
                external_task_id="",
            )


if __name__ == "__main__":
    unittest.main()
