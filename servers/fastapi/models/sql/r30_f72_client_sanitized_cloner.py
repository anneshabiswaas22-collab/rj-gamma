"""SQLModel persistence tables for R30-F72 (Client-Sanitized Case-Study Deck Cloner)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class SanitizedCloneF72(SQLModel, table=True):
    """Normalized tenant-scoped client-sanitized case-study deck clone."""

    __tablename__ = "rj_gamma_sanitized_clones_f72"
    __table_args__ = (
        Index("ix_f72_clone_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f72_clone_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    idempotency_key: str = Field(max_length=128)
    source_deck_id: str = Field(max_length=128)
    source_client_name: str = Field(max_length=160)
    replacement_alias: str = Field(max_length=160)
    sanitized_text: str = Field(default="")
    entity_redaction_count: int = Field(default=0)
    zero_leak_verified: bool = Field(default=False)
    status: str = Field(default="sanitized", max_length=32)
    version: int = Field(default=1)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class RedactionEntityF72(SQLModel, table=True):
    """Child table recording redacted entity types and tokens for a sanitized clone."""

    __tablename__ = "rj_gamma_redaction_entities_f72"
    __table_args__ = (
        Index("ix_f72_entity_tenant_clone", "tenant_id", "clone_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    clone_id: str = Field(max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    entity_type: str = Field(max_length=32)
    replacement_token: str = Field(max_length=160)
    occurrence_count: int = Field(default=0)
    created_at: str = Field(max_length=40)
