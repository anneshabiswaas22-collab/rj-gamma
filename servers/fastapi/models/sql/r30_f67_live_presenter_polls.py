"""SQLModel persistence tables for R30-F67 (Live Presenter Mode, Polls & Phone Remote)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class PresenterSessionF67(SQLModel, table=True):
    """Normalized tenant-scoped live presenter session with QR remote pairing."""

    __tablename__ = "rj_gamma_presenter_sessions_f67"
    __table_args__ = (
        Index("ix_f67_presenter_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f67_presenter_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    idempotency_key: str = Field(max_length=128)
    deck_id: str = Field(max_length=64)
    current_slide_index: int = Field(default=1)
    total_slides: int = Field(default=1)
    qr_join_code: str = Field(max_length=32)
    remote_pairing_hmac: str = Field(max_length=64)
    anon_voting_enabled: bool = Field(default=True)
    status: str = Field(default="live", max_length=32)
    version: int = Field(default=1)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class AudiencePollF67(SQLModel, table=True):
    """Anonymous audience poll child table linked to a live presenter session."""

    __tablename__ = "rj_gamma_audience_polls_f67"
    __table_args__ = (
        Index("ix_f67_poll_tenant_session", "tenant_id", "session_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    session_id: str = Field(index=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    question: str = Field(max_length=300)
    options_json: str = Field(default="[]")
    vote_counts_json: str = Field(default="[]")
    is_open: bool = Field(default=True)
    created_at: str = Field(max_length=40)
