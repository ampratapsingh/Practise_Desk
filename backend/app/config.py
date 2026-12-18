from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Practice Desk API"
    app_env: str = "development"
    secret_key: str = "dev-insecure-secret-change-in-production"
    algorithm: str = "HS256"
    access_token_expire_minutes: int = 720

    database_url: str = "sqlite:///./practice_desk.db"
    storage_dir: Path = Path("./storage")

    max_file_size_mb: int = 25
    max_docs_per_client: int = 50
    enable_background_worker: bool = True

    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    openai_api_key: str = ""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
