"""Layer 1 SQLModel entities for R30-F11 (R07 Telemetry, Error & Usage Metering Hook)."""

from __future__ import annotations

from sqlalchemy import Index, UniqueConstraint
from sqlmodel import Field, SQLModel


class RjGammaTelemetrySloWindowF11(SQLModel, table=True):
    """Primary telemetry SLO window record with HMAC-SHA256 audit integrity seal."""

    __tablename__ = "rj_gamma_telemetry_slo_windows_f11"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_f11_tenant_idem"),
        Index("ix_f11_window_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(max_length=128)
    request_hash: str = Field(max_length=64)
    status: str = Field(default="RECORDED", max_length=32)
    version: int = Field(default=1)
    payload_json: str
    audit_checksum: str = Field(max_length=64)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class RjGammaTelemetrySpanF11(SQLModel, table=True):
    """Child sampled telemetry span bound to an SLO window (cascaded on DELETE)."""

    __tablename__ = "rj_gamma_telemetry_spans_f11"
    __table_args__ = (
        Index("ix_f11_span_window_tenant", "window_id", "tenant_id"),
        Index("ix_f11_span_tenant_trace", "tenant_id", "trace_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    window_id: str = Field(
        index=True,
        max_length=64,
        foreign_key="rj_gamma_telemetry_slo_windows_f11.id",
    )
    tenant_id: str = Field(index=True, max_length=128)
    trace_id: str = Field(max_length=128)
    service_name: str = Field(max_length=128)
    latency_ms: float
    status_code: int
    cost_usd: float
    sampled_reason: str = Field(max_length=64)
    created_at: str = Field(max_length=40)
