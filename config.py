import os
from pathlib import Path
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()

@dataclass
class Config:
    bot_token: str
    admin_ids: list[int]
    storage_dir: Path
    db_path: Path
    max_file_size: int
    default_quota: int
    local_api_url: str | None
    rate_limit_per_min: int
    cleanup_days: int

    @classmethod
    def from_env(cls) -> "Config":
        admins = os.environ.get("ADMIN_IDS", "")
        return cls(
            bot_token=os.environ["BOT_TOKEN"],
            admin_ids=[int(x.strip()) for x in admins.split(",") if x.strip()],
            storage_dir=Path(os.environ.get("STORAGE_DIR", "/mnt/storage")),
            db_path=Path(os.environ.get("DB_PATH", "storage.db")),
            max_file_size=int(os.environ.get("MAX_FILE_SIZE", 2 * 1024**3)),
            default_quota=int(os.environ.get("DEFAULT_QUOTA_GB", "10")) * 1024**3,
            local_api_url=os.environ.get("LOCAL_API_URL") or None,
            rate_limit_per_min=int(os.environ.get("RATE_LIMIT", "20")),
            cleanup_days=int(os.environ.get("CLEANUP_DAYS", "0")),
        )

config = Config.from_env()
