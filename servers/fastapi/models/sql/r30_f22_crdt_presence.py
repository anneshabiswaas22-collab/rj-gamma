"""Layer 1 SQLModel entities for R30-F22 (R11 CRDT Multiplayer Co-Editing & Presence)."""

from __future__ import annotations

from sqlalchemy import Index, UniqueConstraint
from sqlmodel import Field, SQLModel


class RjGammaCrdtSessionF22(SQLModel, table=True):
    """Primary persisted CRDT multiplayer co-editing session state for R30-F22."""

    __tablename__ = "rj_gamma_crdt_sessions_f22"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_f22_tenant_idem"),
        Index("ix_f22_tenant_status", "tenant_id", "status"),
        Index("ix_f22_tenant_doc", "tenant_id", "document_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(max_length=128)
    request_hash: str = Field(max_length=64)
    status: str = Field(default="ACTIVE", max_length=32)
    version: int = Field(default=1)
    document_id: str = Field(max_length=128)
    lamport_clock: int = Field(default=0)
    payload_json: str
    audit_checksum: str = Field(max_length=64)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class RjGammaCrdtOpF22(SQLModel, table=True):
    """Immutable child CRDT operation log entry for LWW state convergence."""

    __tablename__ = "rj_gamma_crdt_ops_f22"
    __table_args__ = (
        Index("ix_f22_ops_session_ts", "session_id", "lamport_ts"),
        Index("ix_f22_ops_tenant_session", "tenant_id", "session_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    session_id: str = Field(index=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    actor_id: str = Field(max_length=128)
    field_path: str = Field(max_length=256)
    lamport_ts: int = Field(default=0)
    op_value_json: str
    created_at: str = Field(max_length=40)
