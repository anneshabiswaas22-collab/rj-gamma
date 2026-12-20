"""SQLModel persistence tables for R30-F73 (Custom React/Tailwind Slide-Component SDK)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class CustomSlideComponentF73(SQLModel, table=True):
    """Normalized tenant-scoped custom React/Tailwind slide component registration."""

    __tablename__ = "rj_gamma_custom_slide_components_f73"
    __table_args__ = (
        Index("ix_f73_comp_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f73_comp_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    idempotency_key: str = Field(max_length=128)
    component_name: str = Field(max_length=160)
    semver: str = Field(default="1.0.0", max_length=32)
    sandbox_policy: str = Field(default="allow-scripts", max_length=64)
    tsx_source_sha256: str = Field(max_length=64)
    zod_schema_json: str = Field(default="{}")
    status: str = Field(default="registered", max_length=32)
    version: int = Field(default=1)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class ComponentSchemaVersionF73(SQLModel, table=True):
    """Versioned Zod/JSON prop schema snapshot for a custom slide component."""

    __tablename__ = "rj_gamma_component_schema_versions_f73"
    __table_args__ = (
        Index("ix_f73_schema_tenant_component", "tenant_id", "component_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    component_id: str = Field(max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    semver: str = Field(max_length=32)
    prop_count: int = Field(default=0)
    schema_sha256: str = Field(max_length=64)
    created_at: str = Field(max_length=40)
