"""Global configuration for ChaosEngine AI backend."""

from typing import List, Optional
from pydantic import ConfigDict, model_validator
from pydantic_settings import BaseSettings


_MEMORY_BACKENDS = {"in_memory", "memory"}
_DATABASE_BACKENDS = {"database", "postgres", "postgresql"}
_DEV_DEFAULT_JWT_SECRET = "chaos-engine-dev-insecure-secret-key-change-in-prod-0987654321"
_MIN_PROD_JWT_SECRET_LENGTH = 32
_PLACEHOLDER_JWT_SECRETS = {
    "changeme",
    "change-me",
    "secret",
    "jwt-secret",
    "your-secret-key",
    "your_jwt_secret_here",
    "replace_with_strong_random_secret_at_least_32_chars",
    "replace-me-with-a-strong-secret-key",
}


def validate_jwt_secret(app_env: str, jwt_secret_key: Optional[str]) -> None:
    """Enforces strong, non-default JWT signing secret in production without exposing the secret."""
    env = (app_env or "").strip().lower()
    if env != "production":
        return

    if not jwt_secret_key or not jwt_secret_key.strip():
        raise RuntimeError(
            "Production startup halted: JWT_SECRET_KEY is missing or empty."
        )

    stripped = jwt_secret_key.strip()
    if stripped == _DEV_DEFAULT_JWT_SECRET:
        raise RuntimeError(
            "Production startup halted: Insecure default development JWT_SECRET_KEY is not permitted in production."
        )

    lowered = stripped.lower()
    if lowered in _PLACEHOLDER_JWT_SECRETS or lowered.startswith("your_") or lowered.startswith("replace_"):
        raise RuntimeError(
            "Production startup halted: Placeholder JWT_SECRET_KEY is not permitted in production."
        )

    if len(stripped) < _MIN_PROD_JWT_SECRET_LENGTH:
        raise RuntimeError(
            f"Production startup halted: JWT_SECRET_KEY must be at least {_MIN_PROD_JWT_SECRET_LENGTH} characters."
        )


def validate_persistence_configuration(
    app_env: str,
    persistence_backend: str,
    database_url: Optional[str],
) -> str:
    """Validates persistence backend and database URL rules for the active environment.

    Returns normalized backend mode ('database' or 'in_memory').
    Raises RuntimeError if configuration violates environment safety rules.
    """
    env = (app_env or "").strip().lower()
    backend = (persistence_backend or "").strip().lower()

    if env == "production":
        if backend in _MEMORY_BACKENDS:
            raise RuntimeError(
                f"Production startup halted: PERSISTENCE_BACKEND='{persistence_backend}' is not permitted in production."
            )
        if backend not in _DATABASE_BACKENDS:
            raise RuntimeError(
                f"Production startup halted: Unsupported PERSISTENCE_BACKEND='{persistence_backend}'. Must be 'database'."
            )
        if not database_url or not database_url.strip():
            raise RuntimeError(
                "Production startup halted: DATABASE_URL is missing or empty."
            )
        if database_url.strip().lower().startswith("sqlite"):
            raise RuntimeError(
                "Production startup halted: SQLite is not permitted in production; PostgreSQL is required."
            )
        return "database"

    if backend in _MEMORY_BACKENDS:
        return "in_memory"

    if backend in _DATABASE_BACKENDS:
        if not database_url or not database_url.strip():
            raise RuntimeError(
                "Database startup halted: DATABASE_URL is missing or empty."
            )
        return "database"

    raise RuntimeError(
        f"Unsupported PERSISTENCE_BACKEND='{persistence_backend}'. Must be 'database' or 'in_memory'."
    )


class Settings(BaseSettings):
    model_config = ConfigDict(env_file=".env", extra="ignore")

    PROJECT_NAME: str = "ChaosEngine AI Backend"
    API_V1_PREFIX: str = "/api/v1"
    DEBUG: bool = False

    # Application & Environment
    APP_ENV: str = "development"  # "development", "testing", "production"
    PERSISTENCE_BACKEND: str = "database"  # "database" or "in_memory" (in_memory only permitted if APP_ENV != "production")

    # Database Configuration (PostgreSQL 16 via asyncpg)
    DATABASE_URL: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/chaosengine"
    DATABASE_POOL_SIZE: int = 10
    DATABASE_MAX_OVERFLOW: int = 20
    DATABASE_POOL_TIMEOUT: int = 30
    DATABASE_POOL_RECYCLE: int = 1800
    DATABASE_ECHO: bool = False

    # Security & Auth
    JWT_SECRET_KEY: str = _DEV_DEFAULT_JWT_SECRET
    JWT_ALGORITHM: str = "HS256"
    JWT_ISSUER: Optional[str] = None
    JWT_AUDIENCE: Optional[str] = None
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # Multi-Tenant & RBAC Defaults
    DEFAULT_CLUSTER_ID: str = "sandbox-alpha-us-east-1"
    ALLOWED_CLUSTERS: List[str] = [
        "sandbox-alpha-us-east-1",
        "sandbox-beta-eu-central-1",
        "sandbox-dev-local-kind",
    ]

    # Kubernetes Settings
    K8S_IN_CLUSTER: bool = False
    KUBECONFIG_PATH: Optional[str] = None
    K8S_PROVISIONING_TIMEOUT_SECONDS: int = 300
    K8S_NAMESPACE_PREFIX: str = "sandbox-"

    # Toxiproxy Control Plane Configuration (Milestone M1B)
    TOXIPROXY_BASE_URL: Optional[str] = "http://127.0.0.1:8474"
    TOXIPROXY_CONNECT_TIMEOUT_SECONDS: float = 2.0
    TOXIPROXY_READ_TIMEOUT_SECONDS: float = 5.0
    TOXIPROXY_MAX_CONNECTIONS: int = 20
    TOXIPROXY_MAX_KEEPALIVE_CONNECTIONS: int = 10
    TOXIPROXY_MAX_RETRIES: int = 2
    TOXIPROXY_AUTH_TOKEN: Optional[str] = None

    # Sandbox Quota Defaults
    DEFAULT_QUOTA_CPU_REQUEST: str = "2"
    DEFAULT_QUOTA_CPU_LIMIT: str = "4"
    DEFAULT_QUOTA_MEMORY_REQUEST: str = "4Gi"
    DEFAULT_QUOTA_MEMORY_LIMIT: str = "8Gi"
    DEFAULT_QUOTA_MAX_PODS: int = 20

    # LLM & AI Postmortem Configuration (Milestone M9)
    LLM_PROVIDER: str = "mock"  # "mock", "groq", "openai"
    LLM_MODEL: str = "llama-3.3-70b-versatile"
    LLM_TIMEOUT_SECONDS: int = 15
    LLM_TEMPERATURE: float = 0.1
    LLM_MAX_TOKENS: int = 2048
    GROQ_API_KEY: Optional[str] = None
    OPENAI_API_KEY: Optional[str] = None

    # CORS
    CORS_ORIGINS: List[str] = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]

    @model_validator(mode="after")
    def _validate_persistence_on_load(self) -> "Settings":
        validate_persistence_configuration(
            app_env=self.APP_ENV,
            persistence_backend=self.PERSISTENCE_BACKEND,
            database_url=self.DATABASE_URL,
        )
        validate_jwt_secret(
            app_env=self.APP_ENV,
            jwt_secret_key=self.JWT_SECRET_KEY,
        )
        return self


settings = Settings()
