"""SQLModel persistence tables for R30-F68 (Zero-Retention E2EE Board & M&A Vault R08)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class E2eeBoardVaultF68(SQLModel, table=True):
    """Normalized tenant-scoped zero-retention E2EE board and M&A vault record."""

    __tablename__ = "rj_gamma_e2ee_board_vaults_f68"
    __table_args__ = (
        Index("ix_f68_vault_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f68_vault_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    idempotency_key: str = Field(max_length=128)
    deck_id: str = Field(max_length=64)
    vault_name: str = Field(max_length=200)
    mls_group_id: str = Field(max_length=128)
    mls_epoch: int = Field(default=1)
    cipher_suite: str = Field(default="AES-256-GCM", max_length=64)
    zdr_enforced: bool = Field(default=True)
    ciphertext_sha256: str = Field(max_length=64)
    status: str = Field(default="sealed", max_length=32)
    version: int = Field(default=1)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class E2eeMlsEnvelopeF68(SQLModel, table=True):
    """Encrypted MLS/AES-GCM envelope artifact stored under a zero-retention E2EE vault."""

    __tablename__ = "rj_gamma_e2ee_mls_envelopes_f68"
    __table_args__ = (
        Index("ix_f68_env_tenant_vault", "tenant_id", "vault_id"),
        Index("ix_f68_env_tenant_epoch", "tenant_id", "vault_id", "epoch"),
    )

    id: str = Field(primary_key=True, max_length=64)
    vault_id: str = Field(max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    epoch: int = Field(default=1)
    nonce_hex: str = Field(max_length=24)
    auth_tag_hex: str = Field(max_length=32)
    ciphertext_b64: str = Field(default="")
    envelope_sha256: str = Field(max_length=64)
    created_at: str = Field(max_length=40)
