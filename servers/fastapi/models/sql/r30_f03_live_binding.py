"""SQLModel tables for Feature R30-F03 (Live R37 SQL Chart & KPI Data Binding)."""

from sqlalchemy import UniqueConstraint
from sqlmodel import Field, SQLModel


class RjGammaCoreF03State(SQLModel, table=True):
    """Primary persisted state for a live read-only SQL chart/KPI data binding."""

    __tablename__ = "rj_gamma_core_f03_state_f03"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_r30_f03_tenant_idem"),
    )

    id: str = Field(primary_key=True)
    tenant_id: str = Field(index=True)
    idempotency_key: str = Field(index=True)
    status: str = Field(default="active")
    version: int = Field(default=1)
    lamport_clock: int = Field(default=1)
    payload_json: str
    payload_hash: str
    audit_checksum: str
    degraded_fallback_used: bool = Field(default=False)
    created_at: str
    updated_at: str


class RjGammaCoreF03Delta(SQLModel, table=True):
    """Per-binding delta snapshot log purged on cascading delete or compaction."""

    __tablename__ = "rj_gamma_core_f03_delta_f03"

    id: str = Field(primary_key=True)
    binding_id: str = Field(index=True)
    tenant_id: str = Field(index=True)
    lamport_clock: int = Field(default=1)
    delta_json: str
    checksum: str
