"""Layer 1 SQLModel persistence models for R30-F33 (Full i18n, RTL & Regional Compliance Pack)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class RjGammaI18nOverrideBundlesF33(SQLModel, table=True):
    __tablename__ = "rj_gamma_i18n_override_bundles_f33"
    __table_args__ = (
        Index("ix_r30_f33_tenant_status", "tenant_id", "status"),
        Index("ix_r30_f33_tenant_idem", "tenant_id", "idempotency_key"),
    )

    id: str = Field(primary_key=True, max_length=128)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(index=True, max_length=128)
    status: str = Field(default="ACTIVE", index=True, max_length=32)
    version: int = Field(default=1)
    locale: str = Field(index=True, max_length=32)
    text_direction: str = Field(default="ltr", max_length=8)
    compliance_region: str = Field(default="GDPR", max_length=16)
    messages_json: str = Field(default="{}")
    gzip_bytes: int = Field(default=0)
    bundle_sha256: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    degraded_fallback_used: bool = Field(default=False)
    created_at: str = Field(max_length=64)
    updated_at: str = Field(max_length=64)


class RjGammaI18nMessageKeysF33(SQLModel, table=True):
    __tablename__ = "rj_gamma_i18n_message_keys_f33"
    __table_args__ = (Index("ix_r30_f33_key_tenant_bundle", "tenant_id", "bundle_id"),)

    id: str = Field(primary_key=True, max_length=128)
    bundle_id: str = Field(index=True, max_length=128)
    tenant_id: str = Field(index=True, max_length=128)
    msg_key: str = Field(max_length=256)
    icu_template: str = Field(default="")
    validated: bool = Field(default=True)
    created_at: str = Field(max_length=64)
