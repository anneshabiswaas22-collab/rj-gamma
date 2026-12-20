"""SQLModel persistence models for R30-F04 (R17 Custom Illustration & Diagram Gen)."""

from sqlalchemy import Column, Text, UniqueConstraint
from sqlmodel import Field, SQLModel


class RjGammaCoreF04State(SQLModel, table=True):
    """Persistent tenant-scoped state for generated custom diagrams and illustrations."""

    __tablename__ = "rj_gamma_core_f04_state_f04"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "idempotency_key",
            name="uq_r30_f04_tenant_idem",
        ),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, nullable=False, max_length=128)
    idempotency_key: str = Field(nullable=False, max_length=256)
    status: str = Field(default="completed", nullable=False, max_length=32)
    version: int = Field(default=1, nullable=False)
    confidence_score: float = Field(default=0.0, nullable=False)
    payload_json: str = Field(sa_column=Column(Text, nullable=False))
    payload_hash: str = Field(nullable=False, max_length=64)
    audit_checksum: str = Field(nullable=False, max_length=64)
    degraded_fallback_used: bool = Field(default=False, nullable=False)
    created_at: str = Field(nullable=False, max_length=64)
    updated_at: str = Field(nullable=False, max_length=64)


class RjGammaCoreF04UsageLedger(SQLModel, table=True):
    """Immutable append-only usage ledger for R30-F04 diagram generation units.

    Deleting a diagram from ``RjGammaCoreF04State`` MUST NEVER delete or decrement
    entries in this table so tenant quota accounting remains tamper-evident.
    """

    __tablename__ = "rj_gamma_core_f04_usage_f04"

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, nullable=False, max_length=128)
    resource_id: str = Field(index=True, nullable=False, max_length=64)
    units_consumed: int = Field(default=1, nullable=False)
    created_at: str = Field(nullable=False, max_length=64)
