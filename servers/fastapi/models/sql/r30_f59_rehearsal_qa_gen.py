"""SQLModel persistence tables for R30-F59 (Speaker-Notes, Pacing & Q&A Rehearsal Gen)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class RehearsalSessionF59(SQLModel, table=True):
    """Normalized tenant-scoped speaker-notes pacing & adversarial Q&A rehearsal session."""

    __tablename__ = "rj_gamma_rehearsal_sessions_f59"
    __table_args__ = (
        Index("ix_f59_rehearsal_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f59_rehearsal_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    idempotency_key: str = Field(max_length=128)
    deck_id: str = Field(max_length=64)
    target_wpm: int = Field(default=135)
    total_words: int = Field(default=0)
    estimated_duration_min: float = Field(default=0.0)
    adversarial_qa_count: int = Field(default=0)
    private_presenter_view: bool = Field(default=True)
    status: str = Field(default="ready", max_length=32)
    version: int = Field(default=1)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class AdversarialQaItemF59(SQLModel, table=True):
    """Generated adversarial board/investor/technical Q&A rehearsal item for R30-F59."""

    __tablename__ = "rj_gamma_adversarial_qa_items_f59"
    __table_args__ = (
        Index("ix_f59_qa_item_tenant_session", "tenant_id", "session_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    session_id: str = Field(max_length=64)
    slide_index: int = Field(default=0)
    question_text: str = Field(max_length=512)
    suggested_answer: str = Field(max_length=1024)
    difficulty: str = Field(default="board", max_length=24)
    created_at: str = Field(max_length=40)
