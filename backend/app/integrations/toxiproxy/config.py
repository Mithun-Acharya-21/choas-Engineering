"""Validated configuration for the async Toxiproxy HTTPX client."""

from typing import Optional
from pydantic import BaseModel, Field, field_validator

from backend.app.core.config import Settings
from backend.app.integrations.toxiproxy.exceptions import ToxiproxyConfigurationError


class ToxiproxyConfig(BaseModel):
    """Explicit, immutable configuration for AsyncToxiproxyClient."""

    base_url: str
    connect_timeout_seconds: float = Field(default=2.0, gt=0.0)
    read_timeout_seconds: float = Field(default=5.0, gt=0.0)
    max_connections: int = Field(default=20, ge=1)
    max_keepalive_connections: int = Field(default=10, ge=0)
    max_retries: int = Field(default=2, ge=0, le=5)
    auth_token: Optional[str] = Field(default=None, repr=False)

    @field_validator("base_url")
    @classmethod
    def _validate_base_url(cls, v: str) -> str:
        cleaned = (v or "").strip().rstrip("/")
        if not cleaned or not (cleaned.startswith("http://") or cleaned.startswith("https://")):
            raise ToxiproxyConfigurationError(
                "TOXIPROXY_BASE_URL must be a non-empty http:// or https:// URL."
            )
        return cleaned

    @classmethod
    def from_settings(cls, app_settings: Settings) -> "ToxiproxyConfig":
        """Builds validated ToxiproxyConfig from global backend Settings."""
        if not app_settings.TOXIPROXY_BASE_URL or not app_settings.TOXIPROXY_BASE_URL.strip():
            raise ToxiproxyConfigurationError(
                "TOXIPROXY_BASE_URL is required and cannot be empty."
            )
        try:
            return cls(
                base_url=app_settings.TOXIPROXY_BASE_URL,
                connect_timeout_seconds=app_settings.TOXIPROXY_CONNECT_TIMEOUT_SECONDS,
                read_timeout_seconds=app_settings.TOXIPROXY_READ_TIMEOUT_SECONDS,
                max_connections=app_settings.TOXIPROXY_MAX_CONNECTIONS,
                max_keepalive_connections=app_settings.TOXIPROXY_MAX_KEEPALIVE_CONNECTIONS,
                max_retries=app_settings.TOXIPROXY_MAX_RETRIES,
                auth_token=app_settings.TOXIPROXY_AUTH_TOKEN,
            )
        except ToxiproxyConfigurationError:
            raise
        except Exception as exc:
            raise ToxiproxyConfigurationError(f"Invalid Toxiproxy configuration: {exc}") from exc
