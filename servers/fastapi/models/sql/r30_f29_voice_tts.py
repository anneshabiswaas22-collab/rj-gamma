"""Layer 1 SQLModel entities for R30-F29 (R02 Multilingual TTS & R10 Voice Command Mode)."""

from __future__ import annotations

from sqlalchemy import Index, UniqueConstraint
from sqlmodel import Field, SQLModel


class RjGammaAudioMediaSessionsF29(SQLModel, table=True):
    """Normalized tenant multilingual TTS & voice command session record for R30-F29."""

    __tablename__ = "rj_gamma_audio_media_sessions_f29"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_f29_tenant_idem"),
        Index("ix_f29_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(max_length=128)
    status: str = Field(default="READY", max_length=32)
    version: int = Field(default=1)
    locale: str = Field(default="en-US", max_length=16)
    voice_id: str = Field(default="aria-neural", max_length=64)
    script_text: str
    vad_threshold: float = Field(default=0.05)
    duration_ms: int = Field(default=0)
    audio_sha256: str = Field(max_length=64)
    payload_json: str
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    degraded_fallback_used: bool = Field(default=False)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class RjGammaAudioChunksF29(SQLModel, table=True):
    """Synthesized PCM16 audio chunk & VAD metadata record for R30-F29."""

    __tablename__ = "rj_gamma_audio_chunks_f29"
    __table_args__ = (
        Index("ix_f29_chunk_tenant_session", "tenant_id", "session_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    session_id: str = Field(
        foreign_key="rj_gamma_audio_media_sessions_f29.id",
        max_length=64,
        index=True,
    )
    tenant_id: str = Field(index=True, max_length=128)
    chunk_index: int = Field(default=0)
    vad_speech_detected: bool = Field(default=False)
    byte_length: int = Field(default=0)
    chunk_sha256: str = Field(max_length=64)
    created_at: str = Field(max_length=40)
