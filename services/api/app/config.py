import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    project_root: Path
    api_key: str
    agent_model: str
    image_model: str
    data_dir: Path
    database_path: Path
    agent_api_key: str = ""
    image_api_key: str = ""
    agent_base_url: str = "https://ark.cn-beijing.volces.com/api/v3"
    image_base_url: str = "https://ark.cn-beijing.volces.com/api/v3"
    max_upload_bytes: int = 30 * 1024 * 1024
    max_paid_tools_per_turn: int = 1
    max_free_tools_per_turn: int = 3
    image_concurrency: int = 1

    @classmethod
    def from_env(cls, project_root: Path) -> "Settings":
        root = project_root.resolve()
        shared_api_key = os.environ.get("ARK_API_KEY", "").strip()
        configured_data_dir = os.environ.get("CREATION_ENGINE_DATA_DIR", "").strip()
        data_dir = Path(configured_data_dir).expanduser().resolve() if configured_data_dir else root / ".data"
        configured_database = os.environ.get("CREATION_ENGINE_DATABASE_PATH", "").strip()
        database_path = (
            Path(configured_database).expanduser().resolve()
            if configured_database
            else data_dir / "creation-engine.sqlite3"
        )
        return cls(
            project_root=root,
            api_key=shared_api_key,
            agent_model=os.environ.get("ARK_AGENT_MODEL", "doubao-seed-evolving").strip()
            or "doubao-seed-evolving",
            image_model=os.environ.get(
                "ARK_IMAGE_MODEL", "doubao-seedream-5-0-pro-260628"
            ).strip()
            or "doubao-seedream-5-0-pro-260628",
            data_dir=data_dir,
            database_path=database_path,
            agent_api_key=os.environ.get("ARK_AGENT_API_KEY", "").strip()
            or shared_api_key,
            image_api_key=os.environ.get("ARK_IMAGE_API_KEY", "").strip()
            or shared_api_key,
            agent_base_url=os.environ.get(
                "ARK_AGENT_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3"
            ).strip()
            or "https://ark.cn-beijing.volces.com/api/v3",
            image_base_url=os.environ.get(
                "ARK_IMAGE_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3"
            ).strip()
            or "https://ark.cn-beijing.volces.com/api/v3",
        )
