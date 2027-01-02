"""Application configuration settings."""

import json
import logging
import platform
import secrets
import sys
import warnings
from enum import StrEnum
from pathlib import Path
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import (
    EmailStr,
    Field,
    HttpUrl,
    PostgresDsn,
    computed_field,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)

# Origin(s) allowed for local development (Vite dev server).
DEV_FRONTEND_ORIGINS: tuple[str, ...] = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
)


def _normalize_origin(value: str) -> str | None:
    value = value.strip()
    if "://" not in value:
        value = f"https://{value}"
    parsed = urlsplit(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    if parsed.path or parsed.query or parsed.fragment:
        return None
    return f"{parsed.scheme}://{parsed.netloc}"


def _preview_hosts(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning("Ignoring malformed VERCEL_RELATED_PROJECTS")
        return []
    if not isinstance(payload, list):
        return []
    hosts: list[str] = []
    for entry in payload:
        preview = entry.get("preview") if isinstance(entry, dict) else None
        if not isinstance(preview, dict):
            continue
        for field in ("customEnvironment", "branch"):
            value = preview.get(field)
            if isinstance(value, str) and value:
                hosts.append(value)
    return hosts


def default_sandbox() -> Literal["vercel", "smol", "docker"]:
    """Use Docker where Smol's virtualization is unavailable, such as an Intel Mac."""
    if sys.platform == "darwin" and platform.machine().lower() in {"x86_64", "i386"}:
        return "docker"
    return "smol"


class LogLevel(StrEnum):
    """Standard library logging level names."""

    CRITICAL = "CRITICAL"
    ERROR = "ERROR"
    WARNING = "WARNING"
    INFO = "INFO"
    DEBUG = "DEBUG"
    NOTSET = "NOTSET"


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        # Use top level .env file (one level above ./backend/)
        env_file="../.env",
        env_ignore_empty=True,
        extra="ignore",
    )
    AGENTS_SANDBOX: Literal["vercel", "smol", "docker"] = Field(default_factory=default_sandbox)
    AGENTS_SANDBOX_IMAGE: str | None = None
    AGENTS_GIT_BASE_URL: HttpUrl | None = None
    AGENTS_SMOL_IMAGE: str = "node:22.18.0-bookworm"
    AGENTS_SMOL_CPUS: int = Field(default=2, gt=0)
    AGENTS_SMOL_MEMORY_MB: int = Field(default=2048, gt=0)
    AGENTS_SMOL_ALLOW_INTERNET_ACCESS: bool = False
    AGENTS_SMOL_CHECKPOINT_DIR: Path = Path.home() / ".gitedge" / "checkpoints"
    AGENTS_DOCKER_IMAGE: str = "node:22.18.0-bookworm"
    AGENTS_DOCKER_CPUS: int = Field(default=2, gt=0)
    AGENTS_DOCKER_MEMORY_MB: int = Field(default=2048, gt=0)
    AGENTS_DOCKER_ALLOW_INTERNET_ACCESS: bool = False
    AGENTS_SANDBOX_TIMEOUT: int = 1800
    AGENTS_MAX_ACTIVE_RUNS: int = 5
    AGENTS_MAX_REQUESTS: int = 100
    AGENTS_OLLAMA_BASE_URL: str | None = None
    RESTATE_INGRESS_URL: str = "http://localhost:8080"
    RESTATE_ADMIN_URL: str = "http://localhost:9070"
    RESTATE_AUTH_TOKEN: str = ""
    RESTATE_IDENTITY_PUBLIC_KEY: str = ""

    API_V1_STR: str = "/api/v1"
    SECRET_KEY: str = secrets.token_urlsafe(32)
    AGENT_CREDENTIALS_KEY: str
    # 60 minutes * 24 hours * 8 days = 8 days
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24 * 8
    # Allow public self-service sign-ups via POST /users/signup.
    SIGNUPS_ENABLED: bool = True
    FRONTEND_HOST: str = "http://localhost:5173"
    VERCEL_ENV: Literal["development", "preview", "production"] = "development"
    # Set by Vercel to the Git branch the deployment was created from.
    VERCEL_GIT_COMMIT_REF: str | None = None
    VERCEL_GIT_COMMIT_SHA: str | None = None
    # Set by Vercel when `relatedProjects` is declared in vercel.json.
    VERCEL_RELATED_PROJECTS: str | None = None

    LOG_LEVEL: LogLevel = LogLevel.INFO

    PROJECT_NAME: str
    SENTRY_DSN: HttpUrl | None = None
    SENTRY_RELEASE: str | None = None
    SENTRY_SAMPLE_RATE: float = 1.0
    DATABASE_URL: PostgresDsn

    @property
    def docker_image(self) -> str:
        """Use the shared image when configured, otherwise the local Docker image."""
        return self.AGENTS_SANDBOX_IMAGE or self.AGENTS_DOCKER_IMAGE

    @property
    def smol_image(self) -> str:
        """Smol pulls from a registry and cannot use a local Docker tag."""
        return self.AGENTS_SANDBOX_IMAGE or self.AGENTS_SMOL_IMAGE

    @model_validator(mode="after")
    def _validate_agent_git_url(self) -> Self:
        url = self.AGENTS_GIT_BASE_URL
        if url and (url.username or url.password or url.query or url.fragment):
            raise ValueError("AGENTS_GIT_BASE_URL must not include credentials, a query or a fragment")
        if url and self.VERCEL_ENV != "development" and url.scheme != "https":
            raise ValueError("AGENTS_GIT_BASE_URL must use HTTPS outside development")
        return self

    @field_validator("DATABASE_URL", mode="before")
    @classmethod
    def _use_psycopg_driver(cls, value: str | PostgresDsn) -> str:
        database_url = str(value)
        for scheme in ("postgres://", "postgresql://"):
            if database_url.startswith(scheme):
                return database_url.replace(scheme, "postgresql+psycopg://", 1)
        return database_url

    # Redis settings
    REDIS_KIND: Literal["redis", "rest"] = "redis"
    REDIS_URL: str = "redis://localhost:6379/0"
    REDIS_PASSWORD: str | None = None

    CACHE_KIND: Literal["auto", "none", "redis", "vercel"] = "auto"
    CACHE_NAMESPACE: str = "gitedge"
    CACHE_TTL: int = 60
    CACHE_IMMUTABLE_TTL: int = 31536000
    OPENCODE_MODELS_CACHE_TTL: int = 900

    # Blob storage settings
    BLOB_STORAGE_KIND: Literal["vercel", "s3"] = "s3"
    BLOB_STORE_ID: str | None = None
    # Access mode of the Vercel Blob store. Must match the store's configuration.
    VERCEL_BLOB_ACCESS: Literal["public", "private"] = "private"
    S3_ENDPOINT: str | None = "127.0.0.1:9000"
    S3_ACCESS_KEY: str | None = "minioadmin"
    S3_SECRET_KEY: str | None = "minioadmin"  # noqa: S105
    S3_BUCKET: str | None = "gitedge"
    S3_SECURE: bool = False

    # Email settings
    SMTP_TLS: bool = True
    SMTP_SSL: bool = False
    SMTP_PORT: int = 587
    SMTP_HOST: str | None = None
    SMTP_USER: str | None = None
    SMTP_PASSWORD: str | None = None
    EMAILS_FROM_EMAIL: EmailStr | None = None
    EMAILS_FROM_NAME: str | None = None

    @model_validator(mode="after")
    def _set_default_emails_from(self) -> Self:
        if not self.EMAILS_FROM_NAME:
            self.EMAILS_FROM_NAME = self.PROJECT_NAME
        return self

    EMAIL_RESET_TOKEN_EXPIRE_HOURS: int = 48

    @computed_field  # type: ignore[prop-decorator]
    @property
    def emails_enabled(self) -> bool:
        """Check if email sending is properly configured."""
        return bool(self.SMTP_HOST and self.EMAILS_FROM_EMAIL)

    FIRST_SUPERUSER: EmailStr
    FIRST_SUPERUSER_PASSWORD: str

    def _check_default_secret(self, var_name: str, value: str | None) -> None:
        if value == "changethis":
            message = (
                f'The value of {var_name} is "changethis", for security, please change it, at least for deployments.'
            )
            if self.VERCEL_ENV == "development":
                warnings.warn(message, stacklevel=1)
            else:
                raise ValueError(message)

    @model_validator(mode="after")
    def _enforce_non_default_secrets(self) -> Self:
        self._check_default_secret("SECRET_KEY", self.SECRET_KEY)
        self._check_default_secret("AGENT_CREDENTIALS_KEY", self.AGENT_CREDENTIALS_KEY)
        for host in self.DATABASE_URL.hosts():
            self._check_default_secret("DATABASE_URL password", host["password"])
        self._check_default_secret("FIRST_SUPERUSER_PASSWORD", self.FIRST_SUPERUSER_PASSWORD)
        return self

    @property
    def cors_origins(self) -> list[str]:
        """Allowed CORS origins for the current environment."""
        if self.VERCEL_ENV == "production":
            candidates = [self.FRONTEND_HOST]
        elif self.VERCEL_ENV == "preview":
            candidates = _preview_hosts(self.VERCEL_RELATED_PROJECTS)
        else:
            candidates = list(DEV_FRONTEND_ORIGINS)

        origins: list[str] = []
        for candidate in candidates:
            normalized = _normalize_origin(candidate)
            if normalized is not None and normalized not in origins:
                origins.append(normalized)
        return origins


settings = Settings()
