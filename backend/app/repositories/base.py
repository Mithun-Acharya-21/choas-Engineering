"""Base repository interfaces and domain persistence exceptions."""

from abc import ABC
from typing import Generic, Optional, TypeVar
from uuid import UUID

T = TypeVar("T")


class RepositoryException(Exception):
    """Base exception for all repository operations."""
    pass


class EntityNotFoundException(RepositoryException):
    """Raised when a requested entity does not exist or belongs to another tenant."""
    pass


class DuplicateEntityException(RepositoryException):
    """Raised when a unique constraint or primary key collides."""
    pass


class TenantIsolationViolationException(RepositoryException):
    """Raised when an operation attempts cross-tenant manipulation."""
    pass


class IdempotencyConflictException(RepositoryException):
    """Raised when the same idempotency key is submitted with a different payload hash."""
    pass


class DatabaseConnectionException(RepositoryException):
    """Raised when the underlying database is unreachable or connection pool exhausted."""
    pass


class IRepository(ABC, Generic[T]):
    """Marker interface for all domain repositories."""
    pass
