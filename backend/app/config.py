from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_version: str = "0.1.0"
    frontend_origin: str = "http://localhost:5173"
    # Docker Compose passes MONGO_URI, local .env files use MONGODB_URL.
    mongodb_url: str = Field(
        default="mongodb://localhost:27017",
        validation_alias=AliasChoices("MONGO_URI", "MONGODB_URL"),
    )
    mongodb_database: str = "tartarus"
    upload_dir: str = "uploads"
    max_upload_size: int = Field(default=20 * 1024 * 1024, gt=0)

    upload_password_key: SecretStr | None = None

    redis_url: str = "redis://localhost:6379/0"
    # Seconds one analyzer may run, and seconds the whole job may run.
    analysis_tool_timeout: float = Field(default=60, gt=0)
    analysis_job_timeout: int = Field(default=300, gt=0)

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )


settings = Settings()
