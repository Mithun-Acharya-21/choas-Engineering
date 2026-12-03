"""Typed Pydantic v2 request and response models for Toxiproxy 2.9.0 API."""

from enum import Enum
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field, field_validator, model_validator


class ToxicType(str, Enum):
    LATENCY = "latency"
    BANDWIDTH = "bandwidth"
    SLOW_CLOSE = "slow_close"
    TIMEOUT = "timeout"
    RESET_PEER = "reset_peer"
    SLICER = "slicer"
    LIMIT_DATA = "limit_data"


class StreamDirection(str, Enum):
    UPSTREAM = "upstream"
    DOWNSTREAM = "downstream"


class ProxyCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    listen: str = Field(..., min_length=3, description="Listen address, e.g. 0.0.0.0:20001")
    upstream: str = Field(..., min_length=3, description="Upstream target, e.g. sample-target:8081")
    enabled: bool = True

    @field_validator("listen", "upstream")
    @classmethod
    def _validate_host_port(cls, v: str) -> str:
        if ":" not in v:
            raise ValueError("Address must include host:port separator ':'")
        return v.strip()


class ProxyUpdateRequest(BaseModel):
    listen: Optional[str] = None
    upstream: Optional[str] = None
    enabled: Optional[bool] = None

    @model_validator(mode="after")
    def _at_least_one_field(self) -> "ProxyUpdateRequest":
        if self.listen is None and self.upstream is None and self.enabled is None:
            raise ValueError("At least one of listen, upstream, or enabled must be provided.")
        return self


def _validate_toxic_attributes(toxic_type: Optional[ToxicType], attrs: Dict[str, Any]) -> None:
    """Validates numeric bounds for standard Toxiproxy 2.9.0 toxic types."""
    if toxic_type == ToxicType.LATENCY:
        if "latency" not in attrs or int(attrs["latency"]) < 0:
            raise ValueError("latency toxic requires non-negative 'latency' (ms)")
        if "jitter" in attrs and int(attrs["jitter"]) < 0:
            raise ValueError("latency toxic 'jitter' must be >= 0")
    elif toxic_type == ToxicType.BANDWIDTH:
        if "rate" not in attrs or int(attrs["rate"]) < 0:
            raise ValueError("bandwidth toxic requires non-negative 'rate' (KB/s)")
    elif toxic_type == ToxicType.TIMEOUT:
        if "timeout" not in attrs or int(attrs["timeout"]) < 0:
            raise ValueError("timeout toxic requires non-negative 'timeout' (ms)")
    elif toxic_type == ToxicType.SLOW_CLOSE:
        if "delay" not in attrs or int(attrs["delay"]) < 0:
            raise ValueError("slow_close toxic requires non-negative 'delay' (ms)")
    elif toxic_type == ToxicType.RESET_PEER:
        if "timeout" in attrs and int(attrs["timeout"]) < 0:
            raise ValueError("reset_peer toxic 'timeout' must be >= 0")


class ToxicCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    type: ToxicType
    stream: StreamDirection = StreamDirection.DOWNSTREAM
    toxicity: float = Field(default=1.0, ge=0.0, le=1.0)
    attributes: Dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_attrs(self) -> "ToxicCreateRequest":
        _validate_toxic_attributes(self.type, self.attributes)
        return self


class ToxicUpdateRequest(BaseModel):
    toxicity: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    attributes: Optional[Dict[str, Any]] = None

    @model_validator(mode="after")
    def _validate_non_empty(self) -> "ToxicUpdateRequest":
        if self.toxicity is None and self.attributes is None:
            raise ValueError("At least one of toxicity or attributes must be provided.")
        return self


class ToxicResponse(BaseModel):
    name: str
    type: str
    stream: str
    toxicity: float
    attributes: Dict[str, Any] = Field(default_factory=dict)


class ProxyResponse(BaseModel):
    name: str
    listen: str
    upstream: str
    enabled: bool
    toxics: List[ToxicResponse] = Field(default_factory=list)


class ToxiproxyVersionResponse(BaseModel):
    version: str
