"""Layer 1 SQLModel persistence models for R30-F43 (Evidence-Anchored Citation & Fact-Guard)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class EvidenceCitationF43(SQLModel, table=True):
    __tablename__ = "rj_gamma_evidence_citations_f43"
    __table_args__ = (
        Index("ix_r30_f43_tenant_idem", "tenant_id", "idempotency_key"),
        Index("ix_r30_f43_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=128)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(index=True, max_length=128)
    deck_id: str = Field(index=True, max_length=128)
    slide_index: int = Field(default=0)
    claim_text: str = Field(max_length=4000)
    source_chunk_id: str | None = Field(default=None, max_length=128)
    footnote_label: str = Field(max_length=256)
    verify_badge_required: bool = Field(default=False)
    ungrounded_ratio: float = Field(default=0.0)
    external_leak_blocked: bool = Field(default=False)
    status: str = Field(default="GROUNDED", index=True, max_length=32)
    version: int = Field(default=1)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=64)
    updated_at: str = Field(max_length=64)


class FactGuardVerdictF43(SQLModel, table=True):
    __tablename__ = "rj_gamma_fact_guard_verdicts_f43"
    __table_args__ = (Index("ix_r30_f43_vrd_tenant_cit", "tenant_id", "citation_id"),)

    id: str = Field(primary_key=True, max_length=128)
    tenant_id: str = Field(index=True, max_length=128)
    citation_id: str = Field(index=True, max_length=128)
    grounded: bool = Field(default=True)
    badge: str = Field(max_length=32)
    confidence: float = Field(default=1.0)
    detail_json: str = Field(default="{}")
    created_at: str = Field(max_length=64)
