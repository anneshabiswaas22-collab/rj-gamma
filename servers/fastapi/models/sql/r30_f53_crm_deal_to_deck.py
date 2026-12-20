"""SQLModel persistence tables for R30-F53 (Bidirectional R26 CRM Deal-to-Deck Engine)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class CrmDealDeckF53(SQLModel, table=True):
    """Normalized tenant-scoped R26 CRM deal-to-deck synthesis record."""

    __tablename__ = "rj_gamma_crm_deal_decks_f53"
    __table_args__ = (
        Index("ix_f53_deal_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f53_deal_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    idempotency_key: str = Field(max_length=128)
    deal_id: str = Field(max_length=64)
    account_name: str = Field(max_length=160)
    r10_call_summary_id: str = Field(max_length=64)
    crm_data_sparse: bool = Field(default=False)
    clarifying_questions_json: str = Field(default="[]")
    generation_latency_sec: float = Field(default=0.0)
    rebac_deal_perm_verified: bool = Field(default=True)
    status: str = Field(default="synthesized", max_length=32)
    version: int = Field(default=1)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class CrmDeckSyncEventF53(SQLModel, table=True):
    """Bidirectional CRM-to-deck / deck-to-CRM sync event ledger for R30-F53."""

    __tablename__ = "rj_gamma_crm_deck_sync_events_f53"
    __table_args__ = (
        Index("ix_f53_sync_tenant_deck", "tenant_id", "deck_record_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    deck_record_id: str = Field(max_length=64)
    direction: str = Field(default="crm_to_deck", max_length=32)
    synced_fields_json: str = Field(default="[]")
    created_at: str = Field(max_length=40)
