"""SQLModel persistence tables for R30-F52 (R09 Remotion Video & R02 Voiceover Bridge)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class RemotionVideoJobF52(SQLModel, table=True):
    """Normalized tenant-scoped Remotion video & R02 voiceover bridge job."""

    __tablename__ = "rj_gamma_remotion_video_jobs_f52"
    __table_args__ = (
        Index("ix_f52_video_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f52_video_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    idempotency_key: str = Field(max_length=128)
    deck_id: str = Field(max_length=64)
    slide_count: int = Field(default=10)
    voice_id: str = Field(default="r02-narrator-en-v1", max_length=64)
    voice_consent_verified: bool = Field(default=False)
    pacing_pass_enabled: bool = Field(default=True)
    word_timestamp_sync: bool = Field(default=True)
    render_duration_sec: float = Field(default=0.0)
    video_manifest_sha256: str = Field(max_length=64)
    status: str = Field(default="rendered", max_length=32)
    version: int = Field(default=1)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class RemotionSceneTrackF52(SQLModel, table=True):
    """Remotion scene track with R02 word-timestamp-synced narration."""

    __tablename__ = "rj_gamma_remotion_scene_tracks_f52"
    __table_args__ = (
        Index("ix_f52_scene_tenant_job", "tenant_id", "job_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    job_id: str = Field(max_length=64)
    scene_index: int = Field(default=0)
    narration_text: str = Field(default="")
    start_ms: int = Field(default=0)
    end_ms: int = Field(default=0)
    created_at: str = Field(max_length=40)
