"""Layer 1 SQLModel persistence models for R30-F41 (Lossless .potx/.pptx Slide-Master Lock)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class SlideMasterVaultF41(SQLModel, table=True):
    """Tenant-scoped slide-master vault storing SHA-256 locks and slot constraints."""

    __tablename__ = "rj_gamma_slide_master_vault_f41"
    __table_args__ = (
        Index("ix_r30_f41_vault_tenant_idem", "tenant_id", "idempotency_key"),
        Index("ix_r30_f41_vault_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=128)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(index=True, max_length=128)
    template_name: str = Field(max_length=256)
    file_format: str = Field(default=".potx", max_length=16)
    master_xml_sha256: str = Field(max_length=64)
    locked_slots_json: str = Field(default="[]")
    exotic_xml_fallback: bool = Field(default=False)
    master_intact_pct: float = Field(default=100.0)
    status: str = Field(default="LOCKED", index=True, max_length=32)
    version: int = Field(default=1)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=64)
    updated_at: str = Field(max_length=64)


class SlideMasterSlotAuditF41(SQLModel, table=True):
    """Audit trail of slot-fill checks and exotic-XML fallback decisions per master."""

    __tablename__ = "rj_gamma_slide_master_slot_audit_f41"
    __table_args__ = (Index("ix_r30_f41_audit_tenant_master", "tenant_id", "master_id"),)

    id: str = Field(primary_key=True, max_length=128)
    tenant_id: str = Field(index=True, max_length=128)
    master_id: str = Field(index=True, max_length=128)
    slot_name: str = Field(max_length=128)
    action: str = Field(max_length=64)
    intact: bool = Field(default=True)
    fallback_used: bool = Field(default=False)
    detail_json: str = Field(default="{}")
    created_at: str = Field(max_length=64)
