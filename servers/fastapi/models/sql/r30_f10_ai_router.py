"""Layer 1 SQLModel entities for R30-F10 (R38 Unified AI Router & DLP Guardrails)."""

from __future__ import annotations

from sqlalchemy import Index, UniqueConstraint
from sqlmodel import Field, SQLModel


class RjGammaAiRoutingTraceF10(SQLModel, table=True):
    """Normalized routing trace and DLP guardrail record for R30-F10."""

    __tablename__ = "rj_gamma_ai_routing_traces_f10"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_f10_tenant_idem"),
        Index("ix_f10_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(max_length=128)
    request_hash: str = Field(max_length=64)
    status: str = Field(default="ROUTED", max_length=32)
    version: int = Field(default=1)
    selected_model: str = Field(max_length=128)
    dlp_findings_count: int = Field(default=0)
    is_deleted: bool = Field(default=False)
    payload_json: str
    audit_checksum: str = Field(max_length=64)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class RjGammaAiDlpUsageLedgerF10(SQLModel, table=True):
    """Immutable AI token & cost accounting ledger (DELETE never decrements usage)."""

    __tablename__ = "rj_gamma_ai_dlp_ledger_f10"
    __table_args__ = (
        Index("ix_f10_ledger_tenant_created", "tenant_id", "created_at"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    trace_id: str = Field(max_length=64)
    selected_model: str = Field(max_length=128)
    prompt_tokens: int
    estimated_cost_usd: float
    router_overhead_ms: float
    created_at: str = Field(max_length=40)
