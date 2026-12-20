"""SQLModel persistence tables for R30-F05 (R11 Multiplayer Live Deck Co-Editing)."""

from __future__ import annotations

from sqlalchemy import UniqueConstraint
from sqlmodel import Field, SQLModel


class RjGammaCoreF05State(SQLModel, table=True):
    """Primary persisted state for a multiplayer live deck co-editing session."""

    __tablename__ = "rj_gamma_core_f05_state_f05"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "idempotency_key",
            name="uq_r30_f05_tenant_idem",
        ),
    )

    id: str = Field(primary_key=True)
    tenant_id: str = Field(index=True)
    idempotency_key: str = Field(index=True)
    status: str = Field(default="active")
    version: int = Field(default=1)
    payload_json: str
    payload_hash: str
    audit_checksum: str
    degraded_fallback_used: bool = Field(default=False)
    created_at: str
    updated_at: str


class RjGammaCoreF05AuditEntry(SQLModel, table=True):
    """Tamper-evident HMAC-SHA256 chained audit log for policy and CRDT mutations."""

    __tablename__ = "rj_gamma_core_f05_audit_f05"

    id: str = Field(primary_key=True)
    session_id: str = Field(index=True)
    tenant_id: str = Field(index=True)
    step_index: int
    previous_checksum: str
    checksum: str
    created_at: str
