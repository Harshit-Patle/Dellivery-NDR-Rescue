from functools import lru_cache
from typing import List
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = "development"
    log_level: str = "INFO"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    database_url: str = "sqlite:///./dellivery_dev.db"

    tms_base_url: str = "https://d2fx6o52qv8n2b.cloudfront.net"
    tms_api_key: str = ""
    tms_rate_limit_per_min: int = 26
    tms_max_retries: int = 5
    tms_timeout_seconds: float = 15.0

    enable_eval_api: bool = True
    enable_poller: bool = False
    poll_interval_seconds: int = 30
    reminder_after_minutes: int = 60

    llm_provider: str = "auto"  # auto | gemini | openai | rules
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.1-flash-lite"
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4o-mini"
    openai_fallback_model: str = ""
    usd_to_inr: float = 85.0

    pilot_pack_dir: str = "../1797841775583-dellivery_pack_v1.1"

    @property
    def cors_origin_list(self) -> List[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
