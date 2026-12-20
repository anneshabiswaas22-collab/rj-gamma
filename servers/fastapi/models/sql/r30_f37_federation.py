"""Layer 1 SQLModel persistence models for R30-F37 (Cross-Org Federated Sharing & Data Marketplace)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class RjGammaEcosystemFederationLinksF37(SQLModel, table=True):
    __tablename__ = "rj_gamma_ecosystem_federation_links_f37"
    __table_args__ = (
        Index("ix_r30_f37_tenant_status", "tenant_id", "status"),
        Index("ix_r30_f37_tenant_idem", "tenant_id", "idempotency_key"),
    )

    id: str = Field(primary_key=True, max_length=128)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(index=True, max_length=128)
    status: str = Field(default="ACTIVE", index=True, max_length=32)
    version: int = Field(default=1)
    partner_org_id: str = Field(index=True, max_length=128)
    shared_capabilities_json: str = Field(default="[]")
    handshake_ms: float = Field(default=0.0)
    negotiated_token_hash: str = Field(max_length=64)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    degraded_fallback_used: bool = Field(default=False)
    created_at: str = Field(max_length=64)
    updated_at: str = Field(max_length=64)


class RjGammaFederationListingF37(SQLModel, table=True):
    __tablename__ = "rj_gamma_federation_listings_f37"
    __table_args__ = (Index("ix_r30_f37_listing_tenant_link", "tenant_id", "link_id"),)

    id: str = Field(primary_key=True, max_length=128)
    link_id: str = Field(index=True, max_length=128)
    tenant_id: str = Field(index=True, max_length=128)
    asset_slug: str = Field(max_length=128)
    license_tier: str = Field(default="team", max_length=32)
    active: bool = Field(default=True)
    created_at: str = Field(max_length=64)
