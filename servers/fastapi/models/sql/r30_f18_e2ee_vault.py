"""Layer 1 SQLModel entities for R30-F18 (R08 Zero-Knowledge E2EE Sensitive Vault Mode)."""

from __future__ import annotations

from sqlalchemy import Index, UniqueConstraint
from sqlmodel import Field, SQLModel


class RjGammaSecurityAuditLedgerF18(SQLModel, table=True):
    """Normalized E2EE vault envelope + Zanzibar ReBAC policy record for R30-F18."""

    __tablename__ = "rj_gamma_security_audit_ledger_f18"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_f18_tenant_idem"),
        Index("ix_f18_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(max_length=128)
    request_hash: str = Field(max_length=64)
    status: str = Field(default="SEALED", max_length=32)
    version: int = Field(default=1)
    vault_name: str = Field(max_length=128)
    key_id: str = Field(max_length=64)
    nonce_b64: str = Field(max_length=64)
    ciphertext_b64: str
    is_deleted: bool = Field(default=False)
    payload_json: str
    audit_checksum: str = Field(max_length=64)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class RjGammaVaultAccessEventF18(SQLModel, table=True):
    """Immutable zero-knowledge vault access & ReBAC audit trail (preserved across DELETE)."""

    __tablename__ = "rj_gamma_vault_access_events_f18"
    __table_args__ = (
        Index("ix_f18_events_tenant_vault", "tenant_id", "vault_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    vault_id: str = Field(max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    actor_subject: str = Field(max_length=128)
    action: str = Field(max_length=64)
    allowed: bool = Field(default=False)
    decision_ms: float = Field(default=0.0)
    created_at: str = Field(max_length=40)
