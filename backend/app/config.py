"""All settings come from environment variables or the .env file in the project root."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[2]
BACKEND_DIR = ROOT_DIR / "backend"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT_DIR / ".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = "development"
    public_base_url: str = ""
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    trust_proxy: bool = False
    rate_limit_per_minute: int = 240

    database_url: str = "postgresql+psycopg://fieldvision:CHANGE_ME@localhost:5432/fieldvision"
    retention_days: int = 30
    retention_interval_hours: float = 6.0
    redis_url: str = "redis://localhost:6379/0"

    model_name: str = "yolov8n.pt"
    conf_threshold: float = 0.35
    iou_threshold: float = 0.5
    image_size: int = 640
    device: str = "cpu"
    torch_threads: int = 0

    tracker_embedder: str = "mobilenet"
    tracker_max_age: int = 30
    tracker_n_init: int = 3

    num_workers: int = 1
    max_sessions_per_worker: int = 2
    queue_max_frames: int = 2
    file_playback: str = "realtime"
    publish_preview: bool = True
    preview_width: int = 640
    preview_quality: int = 70
    db_flush_seconds: float = 1.0
    max_session_restarts: int = 3
    reconnect_give_up_seconds: int = 120
    owner_ttl_seconds: int = 20

    upload_dir: str = "storage/uploads"
    max_upload_mb: int = 200
    allowed_video_extensions: str = ".mp4,.avi,.mov,.mkv,.webm"
    max_frame_bytes: int = 2_000_000

    allow_recording: bool = False
    recordings_dir: str = "storage/recordings"
    rtsp_enabled: bool = False
    local_camera_enabled: bool = False
    serve_frontend: bool = True

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def allowed_extensions(self) -> set[str]:
        return {e.strip().lower() for e in self.allowed_video_extensions.split(",") if e.strip()}

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() == "production"

    def resolve_dir(self, value: str) -> Path:
        p = Path(value)
        return p if p.is_absolute() else ROOT_DIR / p


@lru_cache
def get_settings() -> Settings:
    return Settings()
