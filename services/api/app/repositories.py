import json
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from uuid import uuid4

from .database import DESIGNKIT_SESSION_ID, Database
from .schemas import AssetView, GenerationView, MessageView, SessionView, ToolCallView


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class RootSourceResolutionError(ValueError):
    def __init__(self):
        super().__init__("历史任务的商品原图无法安全定位，请重新上传商品原图")


class AgentRepository:
    def __init__(self, database: Database):
        self.database = database

    def create_session(self, title: str = "新对话") -> SessionView:
        session_id = str(uuid4())
        now = utc_now()
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "INSERT INTO agent_sessions(id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (session_id, title.strip() or "新对话", now, now),
            )
            connection.commit()
        return self.get_session(session_id)

    def get_session(self, session_id: str) -> SessionView:
        row = self._one("SELECT * FROM agent_sessions WHERE id = ?", (session_id,))
        return SessionView(**dict(row))

    def list_sessions(self, limit: int = 50) -> List[SessionView]:
        rows = self._all(
            "SELECT * FROM agent_sessions WHERE id != ? ORDER BY updated_at DESC, id DESC LIMIT ?",
            (DESIGNKIT_SESSION_ID, limit),
        )
        return [SessionView(**dict(row)) for row in rows]

    def create_message(
        self,
        session_id: str,
        role: str,
        content: str,
        client_request_id: Optional[str] = None,
        skill_version: Optional[str] = None,
    ) -> MessageView:
        message_id = str(uuid4())
        now = utc_now()
        try:
            with self.database.connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute(
                    """
                    INSERT INTO agent_messages(
                        id, session_id, role, content, client_request_id, skill_version, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (message_id, session_id, role, content, client_request_id, skill_version, now),
                )
                connection.execute(
                    "UPDATE agent_sessions SET updated_at = ? WHERE id = ?", (now, session_id)
                )
                connection.commit()
        except sqlite3.IntegrityError:
            if client_request_id:
                existing = self.find_message_by_client_request(client_request_id)
                if existing is not None:
                    return existing
            raise
        return self.get_message(message_id)

    def get_message(self, message_id: str) -> MessageView:
        row = self._one("SELECT * FROM agent_messages WHERE id = ?", (message_id,))
        return MessageView(**dict(row))

    def find_message_by_client_request(self, client_request_id: str) -> Optional[MessageView]:
        rows = self._all(
            "SELECT * FROM agent_messages WHERE client_request_id = ? LIMIT 1",
            (client_request_id,),
        )
        return MessageView(**dict(rows[0])) if rows else None

    def list_messages(self, session_id: str, limit: int = 200) -> List[MessageView]:
        rows = self._all(
            """
            SELECT * FROM agent_messages WHERE session_id = ?
            ORDER BY created_at ASC, rowid ASC LIMIT ?
            """,
            (session_id, limit),
        )
        return [MessageView(**dict(row)) for row in rows]

    def create_asset(
        self,
        session_id: str,
        kind: str,
        media_type: str,
        original_name: Optional[str],
        opaque_name: str,
        size_bytes: int,
    ) -> AssetView:
        return self.create_assets(session_id, [(kind, media_type, original_name, opaque_name, size_bytes)])[0]

    def create_assets(
        self, session_id: str, records: List[Tuple[str, str, Optional[str], str, int]],
    ) -> List[AssetView]:
        now = utc_now()
        assets = [
            AssetView(id=str(uuid4()), session_id=session_id, kind=kind, media_type=media_type,
                      original_name=original_name, opaque_name=opaque_name, size_bytes=size_bytes, created_at=now)
            for kind, media_type, original_name, opaque_name, size_bytes in records
        ]
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.executemany(
                """
                INSERT INTO assets(
                    id, session_id, kind, media_type, original_name, opaque_name, size_bytes, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [(asset.id, session_id, asset.kind, asset.media_type, asset.original_name,
                  asset.opaque_name, asset.size_bytes, now) for asset in assets],
            )
            connection.commit()
        return assets

    def get_asset(self, asset_id: str) -> AssetView:
        row = self._one("SELECT * FROM assets WHERE id = ?", (asset_id,))
        return AssetView(**dict(row))

    def get_asset_by_opaque_name(self, opaque_name: str) -> AssetView:
        row = self._one("SELECT * FROM assets WHERE opaque_name = ?", (opaque_name,))
        return AssetView(**dict(row))

    def is_deliverable_asset(self, asset_id: str, session_id: str) -> bool:
        with self.database.connect() as connection:
            return connection.execute(
                """SELECT 1 FROM generation_jobs AS job
                   JOIN assets AS asset ON asset.id = job.output_asset_id AND asset.session_id = job.session_id
                   WHERE job.session_id = ? AND job.output_asset_id = ? AND (
                       (job.status = 'COMPLETED' AND job.quality_source = 'MODEL' AND job.quality_status = 'PASSED') OR
                       (job.status IN ('FAILED', 'COMPLETED') AND EXISTS (
                           SELECT 1 FROM audit_events AS event
                           WHERE event.event_type = 'GENERATION_ADOPTED'
                             AND event.target_type = 'GENERATION' AND event.target_id = job.id
                             AND event.created_at = job.human_adopted_at
                             AND json_extract(event.payload_json, '$.assetId') = job.output_asset_id
                       ))
                   ) LIMIT 1""",
                (session_id, asset_id),
            ).fetchone() is not None or (
                session_id == DESIGNKIT_SESSION_ID and connection.execute(
                    "SELECT 1 FROM designkit_items WHERE asset_id = ? AND adopted_at IS NOT NULL",
                    (asset_id,),
                ).fetchone() is not None
            )

    def is_draft_asset(self, asset_id: str, session_id: str) -> bool:
        with self.database.connect() as connection:
            return connection.execute(
                """SELECT 1 FROM generation_jobs WHERE session_id = ? AND output_asset_id = ?
                   AND status IN ('FAILED', 'COMPLETED') LIMIT 1""",
                (session_id, asset_id),
            ).fetchone() is not None or (
                session_id == DESIGNKIT_SESSION_ID and connection.execute(
                    "SELECT 1 FROM designkit_items WHERE asset_id = ?", (asset_id,),
                ).fetchone() is not None
            )

    def set_generation_adoption(self, generation_id: str, adopted: bool) -> GenerationView:
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """SELECT job.session_id, job.status, job.output_asset_id, job.error_code,
                          asset.session_id AS asset_session_id
                   FROM generation_jobs AS job LEFT JOIN assets AS asset ON asset.id = job.output_asset_id
                   WHERE job.id = ?""", (generation_id,),
            ).fetchone()
            if row is None:
                raise KeyError(generation_id)
            if row["status"] not in ("COMPLETED", "FAILED") or row["asset_session_id"] != row["session_id"]:
                raise ValueError("任务结束并保存候选图后，才可以人工确认。")
            if row["error_code"] == "INTERRUPTED":
                raise ValueError("服务重启中断的任务需要重新生成，不能人工采用。")
            now = utc_now()
            connection.execute(
                "UPDATE generation_jobs SET human_adopted_at = ?, updated_at = ? WHERE id = ?",
                (now if adopted else None, now, generation_id),
            )
            connection.execute(
                """INSERT INTO audit_events(id, event_type, actor_type, actor_id, target_type, target_id,
                                            payload_json, created_at)
                   VALUES (?, ?, 'HUMAN', 'local-user', 'GENERATION', ?, ?, ?)""",
                (str(uuid4()), "GENERATION_ADOPTED" if adopted else "GENERATION_ADOPTION_REVOKED",
                 generation_id, json.dumps({"assetId": row["output_asset_id"], "sessionId": row["session_id"]}), now),
            )
        return self.get_generation(generation_id)

    def create_tool_call(
        self,
        session_id: str,
        message_id: str,
        tool_name: str,
        arguments: Dict[str, Any],
    ) -> ToolCallView:
        call_id = str(uuid4())
        now = utc_now()
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            message = connection.execute(
                "SELECT session_id FROM agent_messages WHERE id = ?", (message_id,)
            ).fetchone()
            if message is None or message["session_id"] != session_id:
                raise ValueError("message does not belong to session")
            connection.execute(
                """
                INSERT INTO tool_calls(
                    id, session_id, message_id, tool_name, arguments_json, status, created_at
                ) VALUES (?, ?, ?, ?, ?, 'PENDING', ?)
                """,
                (call_id, session_id, message_id, tool_name, json.dumps(arguments, ensure_ascii=False), now),
            )
            connection.commit()
        return self.get_tool_call(call_id)

    def complete_tool_call(
        self, call_id: str, result: Dict[str, Any], status: str = "COMPLETED"
    ) -> ToolCallView:
        now = utc_now()
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "UPDATE tool_calls SET result_json = ?, status = ?, completed_at = ? WHERE id = ?",
                (json.dumps(result, ensure_ascii=False), status, now, call_id),
            )
            connection.commit()
        return self.get_tool_call(call_id)

    def get_tool_call(self, call_id: str) -> ToolCallView:
        row = self._one("SELECT * FROM tool_calls WHERE id = ?", (call_id,))
        return self._tool_view(row)

    def list_tool_calls(self, session_id: str) -> List[ToolCallView]:
        return [
            self._tool_view(row)
            for row in self._all(
                "SELECT * FROM tool_calls WHERE session_id = ? ORDER BY created_at, rowid",
                (session_id,),
            )
        ]

    def create_generation(
        self,
        session_id: str,
        tool_call_id: str,
        source_asset_id: str,
        *,
        prompt: str,
        model: str,
        aspect_ratio: str,
        size: str,
        output_format: str,
        parent_generation_id: Optional[str] = None,
        status: str = "QUEUED",
        skill_version: Optional[str] = None,
        root_source_asset_id: Optional[str] = None,
        request_brief: Optional[Dict[str, Any]] = None,
    ) -> GenerationView:
        generation_id = str(uuid4())
        now = utc_now()
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            tool = connection.execute(
                "SELECT session_id FROM tool_calls WHERE id = ?", (tool_call_id,)
            ).fetchone()
            asset_ids = [source_asset_id]
            if root_source_asset_id is not None:
                asset_ids.append(root_source_asset_id)
            assets = connection.execute(
                f"SELECT id, session_id FROM assets WHERE id IN ({','.join('?' for _ in asset_ids)})",
                tuple(asset_ids),
            ).fetchall()
            asset_sessions = {row["id"]: row["session_id"] for row in assets}
            if (tool is None or tool["session_id"] != session_id
                    or any(asset_sessions.get(asset_id) != session_id for asset_id in asset_ids)):
                raise ValueError("generation inputs do not belong to session")
            connection.execute(
                """
                INSERT INTO generation_jobs(
                    id, session_id, tool_call_id, source_asset_id, root_source_asset_id,
                    parent_generation_id, request_brief_json, prompt, status, model,
                    aspect_ratio, size, output_format, skill_version,
                    quality_status, attempt_count,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', 0, ?, ?)
                """,
                (
                    generation_id, session_id, tool_call_id, source_asset_id,
                    root_source_asset_id, parent_generation_id,
                    json.dumps(request_brief, ensure_ascii=False) if request_brief is not None else None,
                    prompt, status, model, aspect_ratio, size, output_format,
                    skill_version, now, now,
                ),
            )
            connection.commit()
        return self.get_generation(generation_id)

    def get_generation(self, generation_id: str) -> GenerationView:
        row = self._one("SELECT * FROM generation_jobs WHERE id = ?", (generation_id,))
        return self._generation_view(row)

    def resolve_root_source_asset_id(
        self, generation_id: str, *, max_depth: int = 100
    ) -> str:
        if max_depth < 1:
            raise ValueError("root resolution depth must be positive")
        visited = set()
        current_id = generation_id
        expected_session_id: Optional[str] = None
        resolved_root_id: Optional[str] = None
        with self.database.connect() as connection:
            for _ in range(max_depth):
                if current_id in visited:
                    raise RootSourceResolutionError()
                visited.add(current_id)
                row = connection.execute(
                    """SELECT id, session_id, source_asset_id, root_source_asset_id,
                              parent_generation_id
                       FROM generation_jobs WHERE id = ?""",
                    (current_id,),
                ).fetchone()
                if row is None:
                    raise RootSourceResolutionError()
                if expected_session_id is None:
                    expected_session_id = row["session_id"]
                elif row["session_id"] != expected_session_id:
                    raise RootSourceResolutionError()

                for asset_id in (row["source_asset_id"], row["root_source_asset_id"]):
                    if asset_id is None:
                        continue
                    asset = connection.execute(
                        "SELECT session_id FROM assets WHERE id = ?", (asset_id,)
                    ).fetchone()
                    if asset is None or asset["session_id"] != expected_session_id:
                        raise RootSourceResolutionError()
                if row["root_source_asset_id"] is not None:
                    if (resolved_root_id is not None
                            and resolved_root_id != row["root_source_asset_id"]):
                        raise RootSourceResolutionError()
                    resolved_root_id = row["root_source_asset_id"]
                if row["parent_generation_id"] is None:
                    if resolved_root_id is not None and resolved_root_id != row["source_asset_id"]:
                        raise RootSourceResolutionError()
                    return row["source_asset_id"]
                current_id = row["parent_generation_id"]
        raise RootSourceResolutionError()

    def list_generations(self, session_id: Optional[str] = None, limit: int = 100) -> List[GenerationView]:
        if session_id:
            rows = self._all(
                "SELECT * FROM generation_jobs WHERE session_id = ? ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (session_id, limit),
            )
        else:
            rows = self._all(
                "SELECT * FROM generation_jobs ORDER BY created_at DESC, rowid DESC LIMIT ?", (limit,)
            )
        return [self._generation_view(row) for row in rows]

    def create_edit_requirement_set(
        self, session_id: str, source_generation_id: str,
        requirements: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        requirement_set_id, now = str(uuid4()), utc_now()
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            generation = connection.execute(
                "SELECT session_id FROM generation_jobs WHERE id = ?", (source_generation_id,)
            ).fetchone()
            if generation is None or generation["session_id"] != session_id:
                raise ValueError("requirement set source does not belong to session")
            connection.execute(
                """INSERT INTO edit_requirement_sets(
                    id, session_id, source_generation_id, requirements_json, created_at
                ) VALUES (?, ?, ?, ?, ?)""",
                (requirement_set_id, session_id, source_generation_id,
                 json.dumps(requirements, ensure_ascii=False), now),
            )
            connection.commit()
        return self.get_edit_requirement_set(requirement_set_id)

    def get_edit_requirement_set(self, requirement_set_id: str) -> Dict[str, Any]:
        item = dict(self._one(
            "SELECT * FROM edit_requirement_sets WHERE id = ?", (requirement_set_id,)
        ))
        item["requirements"] = json.loads(item.pop("requirements_json"))
        return item

    def update_generation(self, generation_id: str, **changes: Any) -> GenerationView:
        allowed = {
            "status", "output_asset_id", "error_code", "error_message",
            "provider_request_id", "completed_at", "size", "skill_version",
            "quality_source", "quality_status", "quality_score", "attempt_count",
            "design",
        }
        invalid = set(changes) - allowed
        if invalid:
            raise ValueError(f"unsupported generation fields: {sorted(invalid)}")
        values = dict(changes)
        if "design" in values:
            design = values.pop("design")
            values["design_json"] = json.dumps(design, ensure_ascii=False) if design is not None else None
        values["updated_at"] = utc_now()
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if "output_asset_id" in values:
                current = connection.execute(
                    "SELECT output_asset_id, human_adopted_at, status FROM generation_jobs WHERE id = ?",
                    (generation_id,),
                ).fetchone()
                if (current is not None and current["human_adopted_at"]
                        and current["output_asset_id"] != values["output_asset_id"]):
                    # An adopted decision belongs to a concrete candidate; replacing the
                    # candidate invalidates it instead of silently carrying it over.
                    values["human_adopted_at"] = None
                    connection.execute(
                        """INSERT INTO audit_events(id, event_type, actor_type, actor_id, target_type,
                                                    target_id, payload_json, created_at)
                           VALUES (?, 'GENERATION_ADOPTION_REVOKED', 'SYSTEM', 'generation-worker',
                                   'GENERATION', ?, ?, ?)""",
                        (str(uuid4()), generation_id,
                         json.dumps({"reason": "output asset replaced"}), values["updated_at"]),
                    )
            assignments = ", ".join(f"{name} = ?" for name in values)
            connection.execute(
                f"UPDATE generation_jobs SET {assignments} WHERE id = ?",
                (*values.values(), generation_id),
            )
            connection.commit()
        return self.get_generation(generation_id)

    def begin_quality_retry(self, generation_id: str) -> bool:
        with self.database.connect() as connection:
            cursor = connection.execute(
                """UPDATE generation_jobs
                   SET status = 'RUNNING', quality_status = 'REVIEWING', completed_at = NULL,
                       quality_score = NULL, error_code = NULL, error_message = NULL, updated_at = ?,
                       quality_retry_count = quality_retry_count + 1
                   WHERE id = ? AND status = 'FAILED' AND error_code = 'QUALITY_REVIEW_ERROR'
                     AND output_asset_id IS NOT NULL AND quality_retry_count < 1""",
                (utc_now(), generation_id),
            )
            return cursor.rowcount == 1

    def create_generation_attempt(
        self, generation_id: str, attempt_number: int, input_asset_id: str,
        prompt: str, *, status: str = "RUNNING",
    ) -> Dict[str, Any]:
        attempt_id, now = str(uuid4()), utc_now()
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            generation = connection.execute(
                "SELECT session_id FROM generation_jobs WHERE id = ?", (generation_id,)
            ).fetchone()
            asset = connection.execute(
                "SELECT session_id FROM assets WHERE id = ?", (input_asset_id,)
            ).fetchone()
            if generation is None or asset is None or generation["session_id"] != asset["session_id"]:
                raise ValueError("attempt input does not belong to generation session")
            connection.execute(
                """INSERT INTO generation_attempts(
                    id, generation_id, attempt_number, input_asset_id, prompt,
                    status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (attempt_id, generation_id, attempt_number, input_asset_id, prompt, status, now),
            )
            connection.commit()
        return self.get_generation_attempt(attempt_id)

    def complete_generation_attempt(
        self, attempt_id: str, *, status: str,
        output_asset_id: Optional[str] = None,
        provider_request_id: Optional[str] = None,
        completed_at: Optional[str] = None,
    ) -> Dict[str, Any]:
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """UPDATE generation_attempts
                   SET status = ?, output_asset_id = ?, provider_request_id = ?, completed_at = ?
                   WHERE id = ?""",
                (status, output_asset_id, provider_request_id, completed_at or utc_now(), attempt_id),
            )
            connection.commit()
        return self.get_generation_attempt(attempt_id)

    def get_generation_attempt(self, attempt_id: str) -> Dict[str, Any]:
        return dict(self._one("SELECT * FROM generation_attempts WHERE id = ?", (attempt_id,)))

    def list_generation_attempts(self, generation_id: str) -> List[Dict[str, Any]]:
        return [dict(row) for row in self._all(
            """SELECT * FROM generation_attempts WHERE generation_id = ?
               ORDER BY attempt_number ASC""",
            (generation_id,),
        )]

    def create_quality_review(
        self, generation_id: str, attempt_id: str, *, verdict: str,
        score: Optional[int], defects: List[Dict[str, Any]], summary: str,
        requirement_checks: Optional[List[Dict[str, Any]]] = None,
        preservation_checks: Optional[List[Dict[str, Any]]] = None,
        reviewer_request_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        review_id, now = str(uuid4()), utc_now()
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            attempt = connection.execute(
                "SELECT generation_id FROM generation_attempts WHERE id = ?", (attempt_id,)
            ).fetchone()
            if attempt is None or attempt["generation_id"] != generation_id:
                raise ValueError("quality review attempt does not belong to generation")
            connection.execute(
                """INSERT INTO quality_reviews(
                    id, generation_id, attempt_id, verdict, score, defects_json,
                    requirement_checks_json, preservation_checks_json,
                    summary, reviewer_request_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (review_id, generation_id, attempt_id, verdict, score,
                 json.dumps(defects, ensure_ascii=False),
                 json.dumps(requirement_checks or [], ensure_ascii=False),
                 json.dumps(preservation_checks or [], ensure_ascii=False), summary,
                 reviewer_request_id, now),
            )
            connection.commit()
        return self.get_quality_review(review_id)

    def get_quality_review(self, review_id: str) -> Dict[str, Any]:
        return self._quality_review_dict(
            self._one("SELECT * FROM quality_reviews WHERE id = ?", (review_id,))
        )

    def get_latest_quality_review(self, generation_id: str) -> Optional[Dict[str, Any]]:
        rows = self._all(
            """SELECT * FROM quality_reviews WHERE generation_id = ?
               ORDER BY created_at DESC, rowid DESC LIMIT 1""",
            (generation_id,),
        )
        return self._quality_review_dict(rows[0]) if rows else None

    def list_quality_reviews(self, generation_id: str) -> List[Dict[str, Any]]:
        return [self._quality_review_dict(row) for row in self._all(
            """SELECT quality_reviews.* FROM quality_reviews
               JOIN generation_attempts
                 ON generation_attempts.id = quality_reviews.attempt_id
               WHERE quality_reviews.generation_id = ?
               ORDER BY generation_attempts.attempt_number ASC, quality_reviews.rowid ASC""",
            (generation_id,),
        )]

    def verified_promotion_repairs(self) -> List[Dict[str, Any]]:
        rows = self._all(
            """SELECT failed.defects_json AS before, passed.defects_json AS after
               FROM generation_jobs AS job
               JOIN quality_reviews AS failed ON failed.generation_id = job.id AND failed.verdict = 'FAILED'
               JOIN quality_reviews AS passed ON passed.generation_id = job.id AND passed.verdict = 'PASSED'
               JOIN generation_attempts AS earlier ON earlier.id = failed.attempt_id
               JOIN generation_attempts AS later ON later.id = passed.attempt_id
               WHERE job.status = 'COMPLETED' AND job.quality_status = 'PASSED'
                 AND job.design_json IS NOT NULL AND earlier.attempt_number < later.attempt_number
               ORDER BY job.completed_at DESC LIMIT 12""",
            (),
        )
        return [{key: json.loads(row[key]) for key in ("before", "after")} for row in rows]

    def upsert_quality_defect_memory(
        self, defect_code: str, guidance: str, evidence: str,
        generation_id: str, *, reenable: bool = False,
    ) -> Dict[str, Any]:
        now = utc_now()
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT * FROM quality_defect_memories WHERE defect_code = ?",
                (defect_code,),
            ).fetchone()
            if existing is None:
                memory_id = str(uuid4())
                connection.execute(
                    """INSERT INTO quality_defect_memories(
                        id, defect_code, occurrence_count, guidance, last_evidence,
                        first_seen_at, last_seen_at, last_generation_id, enabled
                    ) VALUES (?, ?, 1, ?, ?, ?, ?, ?, 1)""",
                    (memory_id, defect_code, guidance, evidence, now, now, generation_id),
                )
            else:
                memory_id = existing["id"]
                enabled = 1 if reenable else existing["enabled"]
                connection.execute(
                    """UPDATE quality_defect_memories
                       SET occurrence_count = occurrence_count + 1,
                           last_evidence = ?, last_seen_at = ?,
                           last_generation_id = ?, enabled = ?
                       WHERE id = ?""",
                    (evidence, now, generation_id, enabled, memory_id),
                )
            connection.commit()
        return self.get_quality_defect_memory(memory_id)

    def get_quality_defect_memory(self, memory_id: str) -> Dict[str, Any]:
        return self._quality_memory_dict(self._one(
            "SELECT * FROM quality_defect_memories WHERE id = ?", (memory_id,)
        ))

    def list_quality_defect_memories(self, *, enabled_only: bool = False) -> List[Dict[str, Any]]:
        where = "WHERE enabled = 1" if enabled_only else ""
        return [self._quality_memory_dict(row) for row in self._all(
            f"SELECT * FROM quality_defect_memories {where} ORDER BY defect_code ASC", ()
        )]

    def update_quality_defect_memory(
        self, memory_id: str, *, enabled: bool,
    ) -> Dict[str, Any]:
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                "UPDATE quality_defect_memories SET enabled = ? WHERE id = ?",
                (int(enabled), memory_id),
            )
            if cursor.rowcount != 1:
                raise KeyError(memory_id)
            connection.commit()
        return self.get_quality_defect_memory(memory_id)

    def delete_quality_defect_memory(self, memory_id: str) -> None:
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                "DELETE FROM quality_defect_memories WHERE id = ?", (memory_id,)
            )
            if cursor.rowcount != 1:
                raise KeyError(memory_id)
            connection.commit()

    def upsert_requirement_failure_memory(
        self, category: str, guidance: str, evidence: str,
        generation_id: str, *, reenable: bool = False,
    ) -> Dict[str, Any]:
        now = utc_now()
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT * FROM requirement_failure_memories WHERE category = ?",
                (category,),
            ).fetchone()
            if existing is None:
                memory_id = str(uuid4())
                connection.execute(
                    """INSERT INTO requirement_failure_memories(
                        id, category, occurrence_count, guidance, last_evidence,
                        last_generation_id, enabled, first_seen_at, last_seen_at
                    ) VALUES (?, ?, 1, ?, ?, ?, 1, ?, ?)""",
                    (memory_id, category, guidance, evidence, generation_id, now, now),
                )
            else:
                memory_id = existing["id"]
                enabled = 1 if reenable else existing["enabled"]
                connection.execute(
                    """UPDATE requirement_failure_memories
                       SET occurrence_count = occurrence_count + 1,
                           last_evidence = ?, last_generation_id = ?,
                           enabled = ?, last_seen_at = ?
                       WHERE id = ?""",
                    (evidence, generation_id, enabled, now, memory_id),
                )
            connection.commit()
        return self.get_requirement_failure_memory(memory_id)

    def get_requirement_failure_memory(self, memory_id: str) -> Dict[str, Any]:
        return self._requirement_failure_memory_dict(self._one(
            "SELECT * FROM requirement_failure_memories WHERE id = ?", (memory_id,)
        ))

    def list_requirement_failure_memories(
        self, *, enabled_only: bool = False
    ) -> List[Dict[str, Any]]:
        where = "WHERE enabled = 1" if enabled_only else ""
        return [self._requirement_failure_memory_dict(row) for row in self._all(
            f"SELECT * FROM requirement_failure_memories {where} ORDER BY category ASC", ()
        )]

    def update_requirement_failure_memory(
        self, memory_id: str, *, enabled: bool
    ) -> Dict[str, Any]:
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                "UPDATE requirement_failure_memories SET enabled = ? WHERE id = ?",
                (int(enabled), memory_id),
            )
            if cursor.rowcount != 1:
                raise KeyError(memory_id)
            connection.commit()
        return self.get_requirement_failure_memory(memory_id)

    def delete_requirement_failure_memory(self, memory_id: str) -> None:
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                "DELETE FROM requirement_failure_memories WHERE id = ?", (memory_id,)
            )
            if cursor.rowcount != 1:
                raise KeyError(memory_id)
            connection.commit()

    def upsert_memory(
        self, scope: str, key: str, value: Any, source_type: str,
        source_message_id: Optional[str], confidence: float,
    ) -> Dict[str, Any]:
        now = utc_now()
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT * FROM memory_items WHERE scope = ? AND key = ?", (scope, key)
            ).fetchone()
            if existing is not None and existing["source_type"] == "EXPLICIT" and source_type == "OBSERVED":
                connection.commit()
                return self._memory_dict(existing)
            if existing is None:
                memory_id = str(uuid4())
                connection.execute(
                    """INSERT INTO memory_items(
                        id, scope, key, value_json, source_type, source_message_id,
                        confidence, enabled, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)""",
                    (memory_id, scope, key, json.dumps(value, ensure_ascii=False), source_type,
                     source_message_id, confidence, now, now),
                )
            else:
                memory_id = existing["id"]
                connection.execute(
                    """UPDATE memory_items SET value_json = ?, source_type = ?,
                        source_message_id = ?, confidence = ?, enabled = 1, updated_at = ?
                        WHERE id = ?""",
                    (json.dumps(value, ensure_ascii=False), source_type, source_message_id,
                     confidence, now, memory_id),
                )
            connection.commit()
        return self.get_memory(memory_id)

    def get_memory(self, memory_id: str) -> Dict[str, Any]:
        return self._memory_dict(self._one("SELECT * FROM memory_items WHERE id = ?", (memory_id,)))

    def list_memories(self) -> List[Dict[str, Any]]:
        return [self._memory_dict(row) for row in self._all(
            "SELECT * FROM memory_items ORDER BY updated_at DESC, id DESC", ()
        )]

    def update_memory(self, memory_id: str, *, value: Any = None, enabled: Optional[bool] = None) -> Dict[str, Any]:
        current = self.get_memory(memory_id)
        next_value = current["value"] if value is None else value
        next_enabled = current["enabled"] if enabled is None else enabled
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "UPDATE memory_items SET value_json = ?, enabled = ?, updated_at = ? WHERE id = ?",
                (json.dumps(next_value, ensure_ascii=False), int(next_enabled), utc_now(), memory_id),
            )
            connection.commit()
        return self.get_memory(memory_id)

    def delete_memory(self, memory_id: str) -> None:
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute("DELETE FROM memory_items WHERE id = ?", (memory_id,))
            if cursor.rowcount != 1:
                raise KeyError(memory_id)
            connection.commit()

    def create_skill_version(
        self, skill_name: str, version: str, status: str, config: Dict[str, Any],
        parent_version_id: Optional[str], risk_level: str,
    ) -> Dict[str, Any]:
        skill_id, now = str(uuid4()), utc_now()
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """INSERT INTO skill_versions(
                    id, skill_name, version, status, config_json, parent_version_id,
                    risk_level, created_at, activated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (skill_id, skill_name, version, status, json.dumps(config, ensure_ascii=False),
                 parent_version_id, risk_level, now, now if status == "ACTIVE" else None),
            )
            connection.commit()
        return self.get_skill_version(skill_id)

    def get_skill_version(self, skill_id: str) -> Dict[str, Any]:
        return self._skill_dict(self._one("SELECT * FROM skill_versions WHERE id = ?", (skill_id,)))

    def get_skill_version_by_version(self, skill_name: str, version: str) -> Dict[str, Any]:
        return self._skill_dict(self._one(
            "SELECT * FROM skill_versions WHERE skill_name = ? AND version = ?", (skill_name, version)
        ))

    def get_active_skill(self, skill_name: str) -> Dict[str, Any]:
        return self._skill_dict(self._one(
            "SELECT * FROM skill_versions WHERE skill_name = ? AND status = 'ACTIVE'", (skill_name,)
        ))

    def list_skill_versions(self, skill_name: str, status: Optional[str] = None) -> List[Dict[str, Any]]:
        if status:
            rows = self._all(
                "SELECT * FROM skill_versions WHERE skill_name = ? AND status = ? ORDER BY created_at DESC",
                (skill_name, status),
            )
        else:
            rows = self._all(
                "SELECT * FROM skill_versions WHERE skill_name = ? ORDER BY created_at DESC", (skill_name,)
            )
        return [self._skill_dict(row) for row in rows]

    def set_skill_status(self, skill_id: str, status: str) -> Dict[str, Any]:
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "UPDATE skill_versions SET status = ?, activated_at = COALESCE(?, activated_at) WHERE id = ?",
                (status, utc_now() if status == "ACTIVE" else None, skill_id),
            )
            connection.commit()
        return self.get_skill_version(skill_id)

    @staticmethod
    def _activate_skill(connection: sqlite3.Connection, target: sqlite3.Row, now: str) -> None:
        connection.execute(
            "UPDATE skill_versions SET status = 'RETIRED' WHERE skill_name = ? AND status = 'ACTIVE' AND id != ?",
            (target["skill_name"], target["id"]),
        )
        connection.execute(
            "UPDATE skill_versions SET status = 'ACTIVE', activated_at = ? WHERE id = ?",
            (now, target["id"]),
        )

    def restore_skill(self, skill_id: str, *, actor_id: str) -> Dict[str, Any]:
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            target = connection.execute("SELECT * FROM skill_versions WHERE id = ?", (skill_id,)).fetchone()
            if target is None:
                raise KeyError(skill_id)
            if target["status"] not in ("ACTIVE", "RETIRED") or target["activated_at"] is None:
                raise ValueError("只能回滚到曾经激活的版本")
            now = utc_now()
            self._activate_skill(connection, target, now)
            self._insert_audit(
                connection, "SKILL_ROLLED_BACK", "USER", actor_id, "SKILL_VERSION", skill_id,
                {"skill_name": target["skill_name"], "version": target["version"]},
            )
            result = connection.execute("SELECT * FROM skill_versions WHERE id = ?", (skill_id,)).fetchone()
            connection.commit()
        return self._skill_dict(result)

    def finish_skill_canary(
        self, skill_name: str, skill_id: str, *, passed: bool, metrics: Dict[str, float],
    ) -> Dict[str, Any]:
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            target = connection.execute(
                "SELECT * FROM skill_versions WHERE id = ? AND skill_name = ?", (skill_id, skill_name),
            ).fetchone()
            if target is None:
                raise KeyError(skill_id)
            if target["status"] != "CANARY":
                raise ValueError("只有灰度中的版本可以提交结果")
            now = utc_now()
            if passed:
                self._activate_skill(connection, target, now)
            else:
                connection.execute("UPDATE skill_versions SET status = 'RETIRED' WHERE id = ?", (skill_id,))
                # While observing a canary, its baseline usually stays active. Restore it only if no version is active.
                connection.execute(
                    """UPDATE skill_versions SET status = 'ACTIVE', activated_at = ?
                    WHERE id = ? AND skill_name = ? AND status = 'RETIRED'
                        AND NOT EXISTS (SELECT 1 FROM skill_versions WHERE skill_name = ? AND status = 'ACTIVE')""",
                    (now, target["parent_version_id"], skill_name, skill_name),
                )
            active = connection.execute(
                "SELECT id FROM skill_versions WHERE skill_name = ? AND status = 'ACTIVE'", (skill_name,),
            ).fetchone()
            if active is None:
                raise ValueError("缺少可以恢复的上一激活版本")
            self._insert_audit(
                connection, "SKILL_ACTIVATED" if passed else "CANARY_ROLLED_BACK", "SYSTEM",
                "learning-service", "SKILL_VERSION", skill_id, {"metrics": metrics, "active_skill_version_id": active["id"]},
            )
            result = connection.execute("SELECT * FROM skill_versions WHERE id = ?", (skill_id,)).fetchone()
            connection.commit()
        return self._skill_dict(result)

    def create_proposal(
        self, skill_version_id: str, summary: str, changes: Dict[str, Any],
        evidence: List[Any], cost_delta: float, permission_delta: Dict[str, Any],
        approval_required: bool, decision: str,
    ) -> Dict[str, Any]:
        proposal_id, now = str(uuid4()), utc_now()
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """INSERT INTO improvement_proposals(
                    id, skill_version_id, summary, changes_json, evidence_json,
                    cost_delta, permission_delta_json, approval_required, decision,
                    created_at, decided_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (proposal_id, skill_version_id, summary, json.dumps(changes, ensure_ascii=False),
                 json.dumps(evidence, ensure_ascii=False), cost_delta,
                 json.dumps(permission_delta, ensure_ascii=False), int(approval_required),
                 decision, now, now if decision in ("AUTO_CANARY", "REJECTED") else None),
            )
            connection.commit()
        return self.get_improvement_proposal(proposal_id)

    def get_improvement_proposal(self, proposal_id: str) -> Dict[str, Any]:
        return self._proposal_dict(self._one(
            "SELECT * FROM improvement_proposals WHERE id = ?", (proposal_id,)
        ))

    def list_improvement_proposals(self) -> List[Dict[str, Any]]:
        return [self._proposal_dict(row) for row in self._all(
            "SELECT * FROM improvement_proposals ORDER BY created_at DESC, id DESC", ()
        )]

    def resolve_pending_proposal(
        self, proposal_id: str, *, actor_id: str, reject_reason: Optional[str] = None,
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            proposal = connection.execute("SELECT * FROM improvement_proposals WHERE id = ?", (proposal_id,)).fetchone()
            if proposal is None:
                raise KeyError(proposal_id)
            skill_id = proposal["skill_version_id"]
            candidate = connection.execute("SELECT * FROM skill_versions WHERE id = ?", (skill_id,)).fetchone()
            if not proposal["approval_required"] or proposal["decision"] != "PENDING_APPROVAL" or candidate["status"] != "PENDING_APPROVAL":
                raise ValueError("该提案当前无需审批")
            if reject_reason is None:
                next_status, decision, event = "CANARY", "APPROVED_CANARY", "PROPOSAL_APPROVED"
                details = {"skill_version_id": skill_id}
            else:
                next_status, decision, event = "RETIRED", "REJECTED_BY_USER", "PROPOSAL_REJECTED"
                details = {"reason": reject_reason}
            connection.execute("UPDATE skill_versions SET status = ? WHERE id = ?", (next_status, skill_id))
            connection.execute(
                "UPDATE improvement_proposals SET decision = ?, decided_at = ? WHERE id = ?",
                (decision, utc_now(), proposal_id),
            )
            self._insert_audit(connection, event, "USER", actor_id, "PROPOSAL", proposal_id, details)
            proposal = connection.execute("SELECT * FROM improvement_proposals WHERE id = ?", (proposal_id,)).fetchone()
            candidate = connection.execute("SELECT * FROM skill_versions WHERE id = ?", (skill_id,)).fetchone()
            connection.commit()
        return self._proposal_dict(proposal), self._skill_dict(candidate)

    def create_evaluation(
        self, skill_version_id: str, baseline_version_id: str,
        dataset_version: str, metrics: Dict[str, Any], passed: bool,
    ) -> Dict[str, Any]:
        evaluation_id, now = str(uuid4()), utc_now()
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """INSERT INTO evaluation_runs(
                    id, skill_version_id, baseline_version_id, dataset_version,
                    metrics_json, passed, created_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (evaluation_id, skill_version_id, baseline_version_id, dataset_version,
                 json.dumps(metrics, ensure_ascii=False), int(passed), now, now),
            )
            connection.commit()
        return {"id": evaluation_id, "skill_version_id": skill_version_id,
                "baseline_version_id": baseline_version_id, "dataset_version": dataset_version,
                "metrics": metrics, "passed": passed, "created_at": now, "completed_at": now}

    def list_evaluations(self) -> List[Dict[str, Any]]:
        results = []
        for row in self._all("SELECT * FROM evaluation_runs ORDER BY created_at DESC, id DESC", ()):
            item = dict(row)
            item["metrics"] = json.loads(item.pop("metrics_json"))
            item["passed"] = bool(item["passed"])
            results.append(item)
        return results

    def append_audit(
        self, event_type: str, actor_type: str, actor_id: str,
        target_type: str, target_id: str, payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            event = self._insert_audit(connection, event_type, actor_type, actor_id, target_type, target_id, payload)
            connection.commit()
        return event

    @staticmethod
    def _insert_audit(
        connection: sqlite3.Connection, event_type: str, actor_type: str, actor_id: str,
        target_type: str, target_id: str, payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        event_id, now = str(uuid4()), utc_now()
        connection.execute(
            """INSERT INTO audit_events(
                id, event_type, actor_type, actor_id, target_type, target_id,
                payload_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (event_id, event_type, actor_type, actor_id, target_type, target_id,
             json.dumps(payload, ensure_ascii=False), now),
        )
        return {"id": event_id, "event_type": event_type, "actor_type": actor_type,
                "actor_id": actor_id, "target_type": target_type, "target_id": target_id,
                "payload": payload, "created_at": now}

    def list_audit_events(self) -> List[Dict[str, Any]]:
        results = []
        for row in self._all("SELECT * FROM audit_events ORDER BY created_at DESC, rowid DESC", ()):
            item = dict(row)
            item["payload"] = json.loads(item.pop("payload_json"))
            results.append(item)
        return results

    def _one(self, sql: str, parameters: tuple) -> sqlite3.Row:
        rows = self._all(sql, parameters)
        if not rows:
            raise KeyError(parameters[0] if parameters else "not found")
        return rows[0]

    def _all(self, sql: str, parameters: tuple) -> List[sqlite3.Row]:
        with self.database.connect() as connection:
            return list(connection.execute(sql, parameters).fetchall())

    @staticmethod
    def _memory_dict(row: sqlite3.Row) -> Dict[str, Any]:
        item = dict(row)
        item["value"] = json.loads(item.pop("value_json"))
        item["enabled"] = bool(item["enabled"])
        return item

    @staticmethod
    def _skill_dict(row: sqlite3.Row) -> Dict[str, Any]:
        item = dict(row)
        item["config"] = json.loads(item.pop("config_json"))
        return item

    @staticmethod
    def _proposal_dict(row: sqlite3.Row) -> Dict[str, Any]:
        item = dict(row)
        item["changes"] = json.loads(item.pop("changes_json"))
        item["evidence"] = json.loads(item.pop("evidence_json"))
        item["permission_delta"] = json.loads(item.pop("permission_delta_json"))
        item["approval_required"] = bool(item["approval_required"])
        return item

    @staticmethod
    def _tool_view(row: sqlite3.Row) -> ToolCallView:
        payload = dict(row)
        payload["arguments"] = json.loads(payload.pop("arguments_json"))
        result_json = payload.pop("result_json")
        payload["result"] = json.loads(result_json) if result_json else None
        return ToolCallView(**payload)

    @staticmethod
    def _quality_review_dict(row: sqlite3.Row) -> Dict[str, Any]:
        item = dict(row)
        item["defects"] = json.loads(item.pop("defects_json"))
        item["requirement_checks"] = json.loads(item.pop("requirement_checks_json", "[]"))
        item["preservation_checks"] = json.loads(item.pop("preservation_checks_json", "[]"))
        return item

    @staticmethod
    def _generation_view(row: sqlite3.Row) -> GenerationView:
        payload = dict(row)
        request_brief_json = payload.pop("request_brief_json", None)
        payload["request_brief"] = json.loads(request_brief_json) if request_brief_json else None
        design_json = payload.pop("design_json", None)
        payload["design"] = json.loads(design_json) if design_json else None
        return GenerationView(**payload)

    @staticmethod
    def _quality_memory_dict(row: sqlite3.Row) -> Dict[str, Any]:
        item = dict(row)
        item["enabled"] = bool(item["enabled"])
        return item

    @staticmethod
    def _requirement_failure_memory_dict(row: sqlite3.Row) -> Dict[str, Any]:
        item = dict(row)
        item["enabled"] = bool(item["enabled"])
        return item
