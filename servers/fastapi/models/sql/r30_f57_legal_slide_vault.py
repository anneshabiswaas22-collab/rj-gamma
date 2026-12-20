"""SQLModel persistence tables for R30-F57 (Synced Corporate Slide & Legal-Footer Vault)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class SyncedVaultSlideF57(SQLModel, table=True):
    """Normalized tenant-scoped legal-locked corporate master slide and footer vault entry."""

    __tablename__ = "rj_gamma_synced_vault_slides_f57"
    __table_args__ = (
        Index("ix_f57_vault_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f57_vault_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    idempotency_key: str = Field(max_length=128)
    vault_key: str = Field(max_length=128)
    title: str = Field(max_length=160)
    legal_footer_text: str = Field(max_length=1024)
    legal_locked: bool = Field(default=True)
    linked_decks_count: int = Field(default=0)
    content_sha256: str = Field(max_length=64)
    status: str = Field(default="active", max_length=32)
    version: int = Field(default=1)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class VaultPushPropagationF57(SQLModel, table=True):
    """Propagation record linking a vault master slide/footer to a target deck for R30-F57."""

    __tablename__ = "rj_gamma_vault_push_propagations_f57"
    __table_args__ = (
        Index("ix_f57_propagation_tenant_slide", "tenant_id", "vault_slide_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    vault_slide_id: str = Field(max_length=64)
    target_deck_id: str = Field(max_length=64)
    synced_version: int = Field(default=1)
    propagation_status: str = Field(default="synced", max_length=32)
    created_at: str = Field(max_length=40)
