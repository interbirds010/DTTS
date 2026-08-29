from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings loaded from the repository-level .env file."""

    app_name: str = "DTTS AI Server"
    app_version: str = "0.1.0"
    ai_host: str = "127.0.0.1"
    ai_port: int = 8001
    gpt_sovits_api_url: str = "http://127.0.0.1:9880"
    gpt_sovits_timeout_seconds: float = 180.0
    tts_max_text_length: int = 500
    tts_prompts_dir: Path = Path("services/ai/prompts")
    tts_default_voice_id: str = "nari"
    voice_training_dir: Path = Path("storage/voice-training")
    project_root: Path = Path(".")
    gpt_sovits_python: Path = Path.home() / "miniforge3/envs/dtts-gpt-sovits/python.exe"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()
