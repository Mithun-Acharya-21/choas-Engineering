"""Structured exception hierarchy for the async Toxiproxy control-plane client."""

from typing import Optional


class ToxiproxyError(Exception):
    """Base exception for all Toxiproxy integration errors."""


class ToxiproxyConfigurationError(ToxiproxyError):
    """Raised when required Toxiproxy client configuration is missing or invalid."""


class ToxiproxyConnectionError(ToxiproxyError):
    """Raised when a network connection to the Toxiproxy API cannot be established."""


class ToxiproxyTimeoutError(ToxiproxyError):
    """Raised when a Toxiproxy API connect or read operation times out."""


class ToxiproxyInvalidPayloadError(ToxiproxyError):
    """Raised when Toxiproxy returns non-JSON or an unexpected response schema."""


class ToxiproxyResponseError(ToxiproxyError):
    """Base exception for HTTP error responses returned by Toxiproxy."""

    def __init__(
        self,
        message: str,
        status_code: int,
        method: str,
        path: str,
        detail: Optional[str] = None,
    ):
        self.status_code = status_code
        self.method = method
        self.path = path
        self.detail = detail
        super().__init__(message)


class ToxiproxyBadRequestError(ToxiproxyResponseError):
    """HTTP 400 Bad Request from Toxiproxy."""


class ToxiproxyNotFoundError(ToxiproxyResponseError):
    """HTTP 404 Not Found from Toxiproxy."""


class ToxiproxyConflictError(ToxiproxyResponseError):
    """HTTP 409 Conflict from Toxiproxy (e.g., duplicate proxy or toxic name)."""


class ToxiproxyServerError(ToxiproxyResponseError):
    """HTTP 5xx Server Error from Toxiproxy."""
