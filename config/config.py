"""Centralised application configuration using Pydantic settings."""

from functools import lru_cache
import logging
import os
from pathlib import Path
from typing import List

from dotenv import load_dotenv
from google import genai
from pydantic import Field, HttpUrl, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)


_ENV_PATH = Path(__file__).resolve().parent.parent / ".env"
load_dotenv(dotenv_path=_ENV_PATH, override=False)


class AppSettings(BaseSettings):
    """Runtime configuration for enrichment services."""

    # Gemini / Vertex AI configuration
    vertex_ai_project_id: str = Field(..., alias="VERTEX_AI_PROJECT_ID")
    vertex_ai_location: str = Field("us-central1", alias="VERTEX_AI_LOCATION")
    gemini_default_model: str = Field("gemini-2.5-flash", alias="GEMINI_DEFAULT_MODEL")
    gemini_contact_model: str = Field("gemini-2.5-flash-lite", alias="GEMINI_CONTACT_MODEL")
    google_application_credentials: str | None = Field(
        default=None, alias="GOOGLE_APPLICATION_CREDENTIALS"
    )

    # Brave Search API configuration
    brave_api_key: str = Field(..., alias="BRAVE_API_KEY")
    brave_search_endpoint: HttpUrl = Field(
        "https://api.search.brave.com/res/v1/web/search",
        alias="BRAVE_SEARCH_ENDPOINT",
    )
    brave_rate_limit_per_minute: int = Field(45, alias="BRAVE_RATE_LIMIT_PER_MINUTE")

    # Redis / Celery configuration
    redis_connection_uri: str = Field(
        "redis://default:T4Fzxi0KwjHVzpx5uwAn65rnBcHD5UH1@redis-13511.c238.us-central1-2.gce.redns.redis-cloud.com:13511",
        alias="REDIS_CONNECTION_URI",
    )
    redis_broker_db: int = Field(0, alias="REDIS_BROKER_DB")
    redis_backend_db: int = Field(0, alias="REDIS_BACKEND_DB")
    celery_broker_url: str | None = Field(
        default=None,
        alias="CELERY_BROKER_URL",
    )
    celery_result_backend: str | None = Field(
        default=None,
        alias="CELERY_RESULT_BACKEND",
    )
    celery_task_soft_time_limit: int = Field(120, alias="CELERY_TASK_SOFT_TIME_LIMIT")
    celery_worker_concurrency: int = Field(2, alias="CELERY_WORKER_CONCURRENCY")

    # Enrichment settings
    enrichment_batch_size: int = Field(5, alias="ENRICHMENT_BATCH_SIZE")
    enrichment_contact_fields: List[str] = Field(
        default_factory=lambda: ["email", "phone", "linkedin_url", "personal_website"],
        alias="ENRICHMENT_CONTACT_FIELDS",
    )

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    @model_validator(mode="after")
    def _derive_redis_urls(self) -> "AppSettings":
        """Populate Celery URLs from the shared Redis connection when not explicitly set."""

        base_uri = self.redis_connection_uri.rstrip("/")

        broker_db = self.redis_broker_db
        backend_db = self.redis_backend_db

        if broker_db != backend_db:
            logger.warning(
                "Redis Cloud only supports DB0; forcing broker DB from %s to 0", broker_db
            )
            broker_db = 0

        if backend_db != broker_db:
            logger.warning(
                "Redis Cloud only supports DB0; forcing backend DB from %s to %s",
                backend_db,
                broker_db,
            )
            backend_db = broker_db

        self.redis_broker_db = broker_db
        self.redis_backend_db = backend_db

        if not self.celery_broker_url:
            self.celery_broker_url = f"{base_uri}/{broker_db}"

        if not self.celery_result_backend:
            self.celery_result_backend = f"{base_uri}/{backend_db}"

        return self


@lru_cache(maxsize=1)
def get_settings() -> AppSettings:
    """Return cached settings instance."""

    return AppSettings()  # type: ignore[call-arg]


settings = get_settings()

if settings.google_application_credentials and not os.getenv("GOOGLE_APPLICATION_CREDENTIALS"):
    os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = settings.google_application_credentials


@lru_cache(maxsize=1)
def get_gemini_client() -> genai.Client:
    """Return a cached Gemini client configured for Vertex AI."""

    return genai.Client(
        vertexai=True,
        project=settings.vertex_ai_project_id,
        location=settings.vertex_ai_location,
    )


gemini_client = get_gemini_client()


