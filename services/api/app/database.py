import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Iterator


DESIGNKIT_SESSION_ID = "designkit-suites"


SCHEMA = """
CREATE TABLE IF NOT EXISTS agent_sessions (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_messages (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES agent_sessions(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('USER', 'ASSISTANT', 'TOOL')),
    content TEXT NOT NULL,
    client_request_id TEXT,
    skill_version TEXT,
    created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_agent_messages_client_request
    ON agent_messages(client_request_id) WHERE client_request_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_agent_messages_session ON agent_messages(session_id, created_at, id);

CREATE TABLE IF NOT EXISTS assets (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES agent_sessions(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('UPLOAD', 'GENERATION')),
    media_type TEXT NOT NULL,
    original_name TEXT,
    opaque_name TEXT NOT NULL UNIQUE,
    size_bytes INTEGER NOT NULL CHECK (size_bytes >= 0),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_assets_session ON assets(session_id, created_at, id);

CREATE TABLE IF NOT EXISTS designkit_suites (
    id TEXT PRIMARY KEY,
    request_id TEXT NOT NULL UNIQUE,
    source_asset_id TEXT NOT NULL REFERENCES assets(id),
    options_json TEXT NOT NULL,
    batch_id TEXT,
    status TEXT NOT NULL,
    total INTEGER NOT NULL DEFAULT 0,
    poll_state_json TEXT NOT NULL DEFAULT '{}',
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS designkit_items (
    id TEXT PRIMARY KEY,
    suite_id TEXT NOT NULL REFERENCES designkit_suites(id) ON DELETE CASCADE,
    slot TEXT NOT NULL,
    position INTEGER NOT NULL,
    label TEXT NOT NULL,
    asset_id TEXT NOT NULL REFERENCES assets(id),
    adopted_at TEXT,
    UNIQUE(suite_id, slot)
);
CREATE INDEX IF NOT EXISTS idx_designkit_items_asset ON designkit_items(asset_id);

CREATE TABLE IF NOT EXISTS tool_calls (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES agent_sessions(id) ON DELETE CASCADE,
    message_id TEXT NOT NULL REFERENCES agent_messages(id) ON DELETE CASCADE,
    tool_name TEXT NOT NULL,
    arguments_json TEXT NOT NULL,
    result_json TEXT,
    status TEXT NOT NULL CHECK (status IN ('PENDING', 'COMPLETED', 'FAILED', 'REJECTED')),
    created_at TEXT NOT NULL,
    completed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_tool_calls_session ON tool_calls(session_id, created_at, id);

CREATE TABLE IF NOT EXISTS generation_jobs (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES agent_sessions(id) ON DELETE CASCADE,
    tool_call_id TEXT NOT NULL REFERENCES tool_calls(id),
    source_asset_id TEXT NOT NULL REFERENCES assets(id),
    root_source_asset_id TEXT REFERENCES assets(id),
    parent_generation_id TEXT REFERENCES generation_jobs(id),
    request_brief_json TEXT,
    design_json TEXT,
    prompt TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('QUEUED', 'RUNNING', 'COMPLETED', 'FAILED')),
    model TEXT NOT NULL,
    aspect_ratio TEXT NOT NULL,
    size TEXT NOT NULL,
    output_format TEXT NOT NULL,
    output_asset_id TEXT REFERENCES assets(id),
    human_adopted_at TEXT,
    error_code TEXT,
    error_message TEXT,
    provider_request_id TEXT,
    skill_version TEXT,
    quality_source TEXT NOT NULL DEFAULT 'LEGACY'
        CHECK (quality_source IN ('MODEL', 'LOCAL', 'LEGACY')),
    quality_status TEXT NOT NULL DEFAULT 'UNREVIEWED'
        CHECK (quality_status IN ('UNREVIEWED', 'PENDING', 'REVIEWING', 'REPAIRING', 'PASSED', 'FAILED', 'ERROR')),
    quality_score INTEGER CHECK (quality_score IS NULL OR (quality_score >= 0 AND quality_score <= 100)),
    attempt_count INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0 AND attempt_count <= 2),
    quality_retry_count INTEGER NOT NULL DEFAULT 0 CHECK (quality_retry_count >= 0 AND quality_retry_count <= 1),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_generation_jobs_session ON generation_jobs(session_id, created_at, id);
CREATE INDEX IF NOT EXISTS idx_generation_jobs_status ON generation_jobs(status, created_at, id);

CREATE TABLE IF NOT EXISTS generation_attempts (
    id TEXT PRIMARY KEY,
    generation_id TEXT NOT NULL REFERENCES generation_jobs(id) ON DELETE CASCADE,
    attempt_number INTEGER NOT NULL CHECK (attempt_number IN (1, 2)),
    input_asset_id TEXT NOT NULL REFERENCES assets(id),
    output_asset_id TEXT REFERENCES assets(id),
    prompt TEXT NOT NULL,
    provider_request_id TEXT,
    status TEXT NOT NULL CHECK (status IN ('RUNNING', 'COMPLETED', 'FAILED')),
    created_at TEXT NOT NULL,
    completed_at TEXT,
    UNIQUE(generation_id, attempt_number)
);
CREATE INDEX IF NOT EXISTS idx_generation_attempts_generation
    ON generation_attempts(generation_id, attempt_number);

CREATE TABLE IF NOT EXISTS quality_reviews (
    id TEXT PRIMARY KEY,
    generation_id TEXT NOT NULL REFERENCES generation_jobs(id) ON DELETE CASCADE,
    attempt_id TEXT NOT NULL REFERENCES generation_attempts(id) ON DELETE CASCADE,
    verdict TEXT NOT NULL CHECK (verdict IN ('PASSED', 'FAILED', 'ERROR')),
    score INTEGER CHECK (score IS NULL OR (score >= 0 AND score <= 100)),
    defects_json TEXT NOT NULL,
    requirement_checks_json TEXT NOT NULL DEFAULT '[]',
    preservation_checks_json TEXT NOT NULL DEFAULT '[]',
    summary TEXT NOT NULL,
    reviewer_request_id TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_quality_reviews_generation
    ON quality_reviews(generation_id, created_at, id);

CREATE TABLE IF NOT EXISTS edit_requirement_sets (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES agent_sessions(id) ON DELETE CASCADE,
    source_generation_id TEXT NOT NULL REFERENCES generation_jobs(id) ON DELETE CASCADE,
    requirements_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_edit_requirement_sets_session_source
    ON edit_requirement_sets(session_id, source_generation_id, created_at, id);

CREATE TABLE IF NOT EXISTS requirement_failure_memories (
    id TEXT PRIMARY KEY,
    category TEXT NOT NULL UNIQUE
        CHECK (category IN ('TEXTURE_DETAIL', 'SCENE_COLOR', 'COMPOSITION_LAYOUT', 'DETAIL_CLEANUP', 'OTHER')),
    occurrence_count INTEGER NOT NULL CHECK (occurrence_count >= 1),
    guidance TEXT NOT NULL,
    last_evidence TEXT NOT NULL,
    last_generation_id TEXT NOT NULL REFERENCES generation_jobs(id),
    enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS quality_defect_memories (
    id TEXT PRIMARY KEY,
    defect_code TEXT NOT NULL UNIQUE,
    occurrence_count INTEGER NOT NULL CHECK (occurrence_count >= 1),
    guidance TEXT NOT NULL,
    last_evidence TEXT NOT NULL,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    last_generation_id TEXT NOT NULL REFERENCES generation_jobs(id),
    enabled INTEGER NOT NULL CHECK (enabled IN (0, 1))
);

CREATE TABLE IF NOT EXISTS memory_items (
    id TEXT PRIMARY KEY,
    scope TEXT NOT NULL,
    key TEXT NOT NULL,
    value_json TEXT NOT NULL,
    source_type TEXT NOT NULL CHECK (source_type IN ('EXPLICIT', 'OBSERVED')),
    source_message_id TEXT,
    confidence REAL NOT NULL CHECK (confidence >= 0 AND confidence <= 1),
    enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(scope, key)
);

CREATE TABLE IF NOT EXISTS skill_versions (
    id TEXT PRIMARY KEY,
    skill_name TEXT NOT NULL,
    version TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('DRAFT', 'EVALUATING', 'PENDING_APPROVAL', 'CANARY', 'ACTIVE', 'RETIRED')),
    config_json TEXT NOT NULL,
    parent_version_id TEXT REFERENCES skill_versions(id),
    risk_level TEXT NOT NULL,
    created_at TEXT NOT NULL,
    activated_at TEXT,
    UNIQUE(skill_name, version)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_one_active_skill
    ON skill_versions(skill_name) WHERE status = 'ACTIVE';

CREATE TABLE IF NOT EXISTS improvement_proposals (
    id TEXT PRIMARY KEY,
    skill_version_id TEXT NOT NULL REFERENCES skill_versions(id),
    summary TEXT NOT NULL,
    changes_json TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    cost_delta REAL NOT NULL,
    permission_delta_json TEXT NOT NULL,
    approval_required INTEGER NOT NULL CHECK (approval_required IN (0, 1)),
    decision TEXT NOT NULL,
    created_at TEXT NOT NULL,
    decided_at TEXT
);

CREATE TABLE IF NOT EXISTS evaluation_runs (
    id TEXT PRIMARY KEY,
    skill_version_id TEXT NOT NULL REFERENCES skill_versions(id),
    baseline_version_id TEXT NOT NULL REFERENCES skill_versions(id),
    dataset_version TEXT NOT NULL,
    metrics_json TEXT NOT NULL,
    passed INTEGER NOT NULL CHECK (passed IN (0, 1)),
    created_at TEXT NOT NULL,
    completed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_events (
    id TEXT PRIMARY KEY,
    event_type TEXT NOT NULL,
    actor_type TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    target_type TEXT NOT NULL,
    target_id TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS audit_events_no_update
BEFORE UPDATE ON audit_events BEGIN SELECT RAISE(ABORT, 'audit events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_events_no_delete
BEFORE DELETE ON audit_events BEGIN SELECT RAISE(ABORT, 'audit events are append-only'); END;
"""


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(str(self.path), timeout=30, isolation_level=None)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA busy_timeout = 30000")
            with connection:
                yield connection

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(SCHEMA)
            connection.execute("BEGIN IMMEDIATE")
            self._migrate_quality_columns(connection)
            designkit_columns = {row["name"] for row in connection.execute("PRAGMA table_info(designkit_suites)")}
            if "poll_state_json" not in designkit_columns:
                connection.execute("ALTER TABLE designkit_suites ADD COLUMN poll_state_json TEXT NOT NULL DEFAULT '{}'")

    @staticmethod
    def _migrate_quality_columns(connection: sqlite3.Connection) -> None:
        generation_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(generation_jobs)")
        }
        generation_migrations = {
            "quality_source": (
                "ALTER TABLE generation_jobs ADD COLUMN quality_source "
                "TEXT NOT NULL DEFAULT 'LEGACY' CHECK (quality_source IN ('MODEL', 'LOCAL', 'LEGACY'))"
            ),
            "quality_status": (
                "ALTER TABLE generation_jobs ADD COLUMN quality_status "
                "TEXT NOT NULL DEFAULT 'UNREVIEWED'"
            ),
            "quality_score": "ALTER TABLE generation_jobs ADD COLUMN quality_score INTEGER",
            "attempt_count": (
                "ALTER TABLE generation_jobs ADD COLUMN attempt_count "
                "INTEGER NOT NULL DEFAULT 0"
            ),
            "root_source_asset_id": (
                "ALTER TABLE generation_jobs ADD COLUMN root_source_asset_id "
                "TEXT REFERENCES assets(id)"
            ),
            "request_brief_json": (
                "ALTER TABLE generation_jobs ADD COLUMN request_brief_json TEXT"
            ),
            "design_json": "ALTER TABLE generation_jobs ADD COLUMN design_json TEXT",
            "human_adopted_at": "ALTER TABLE generation_jobs ADD COLUMN human_adopted_at TEXT",
            "quality_retry_count": (
                "ALTER TABLE generation_jobs ADD COLUMN quality_retry_count "
                "INTEGER NOT NULL DEFAULT 0 CHECK (quality_retry_count >= 0 AND quality_retry_count <= 1)"
            ),
        }
        for name, sql in generation_migrations.items():
            if name not in generation_columns:
                connection.execute(sql)
        review_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(quality_reviews)")
        }
        review_migrations = {
            "requirement_checks_json": (
                "ALTER TABLE quality_reviews ADD COLUMN requirement_checks_json "
                "TEXT NOT NULL DEFAULT '[]'"
            ),
            "preservation_checks_json": (
                "ALTER TABLE quality_reviews ADD COLUMN preservation_checks_json "
                "TEXT NOT NULL DEFAULT '[]'"
            ),
        }
        for name, sql in review_migrations.items():
            if name not in review_columns:
                connection.execute(sql)
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_generation_jobs_quality "
            "ON generation_jobs(quality_status, created_at, id)"
        )

    def recover_interrupted_jobs(self) -> int:
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                """
                UPDATE generation_jobs
                SET status = 'FAILED', error_code = 'INTERRUPTED',
                    quality_status = 'ERROR',
                    error_message = '本地服务重启，任务已安全停止，请明确要求重试。',
                    updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now'),
                    completed_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                WHERE status IN ('QUEUED', 'RUNNING')
                """
            )
            connection.commit()
            return cursor.rowcount
