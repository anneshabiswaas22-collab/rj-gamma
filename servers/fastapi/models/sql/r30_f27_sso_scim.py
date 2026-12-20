"""Layer 1 SQLModel entities for R30-F27 (SSO SAML/OIDC, SCIM & Immutable Audit Log)."""

from __future__ import annotations

from sqlalchemy import Index, UniqueConstraint
from sqlmodel import Field, SQLModel


class RjGammaEnterpriseScimSyncF27(SQLModel, table=True):
    """Normalized enterprise SSO/SCIM synchronization record for R30-F27."""

    __tablename__ = "rj_gamma_enterprise_scim_sync_f27"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_f27_tenant_idem"),
        Index("ix_f27_sync_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(max_length=128)
    status: str = Field(default="ACTIVE", max_length=32)
    version: int = Field(default=1)
    idp_protocol: str = Field(max_length=16)
    idp_issuer: str = Field(max_length=512)
    scim_group: str = Field(max_length=256)
    rebac_relation: str = Field(max_length=128)
    tuples_json: str = Field(default="[]")
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    degraded_fallback_used: bool = Field(default=False)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class RjGammaEnterpriseAuditChainF27(SQLModel, table=True):
    """Append-only hash-chained enterprise audit log entry for R30-F27."""

    __tablename__ = "rj_gamma_enterprise_audit_chain_f27"
    __table_args__ = (
        UniqueConstraint("sync_id", "seq_no", name="uq_f27_audit_sync_seq"),
        Index("ix_f27_audit_tenant_sync", "tenant_id", "sync_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    sync_id: str = Field(index=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    seq_no: int = Field(ge=1)
    action: str = Field(max_length=64)
    actor_id: str = Field(max_length=128)
    previous_hash: str = Field(max_length=64)
    entry_hash: str = Field(max_length=64)
    created_at: str = Field(max_length=40)
