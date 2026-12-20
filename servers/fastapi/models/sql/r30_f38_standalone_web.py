"""Layer 1 SQLModel persistence models for R30-F38 (Standalone Web Application)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class RjGammaStandaloneWebShellF38(SQLModel, table=True):
    __tablename__ = "rj_gamma_standalone_web_shell_f38"
    __table_args__ = (
        Index("ix_r30_f38_tenant_status", "tenant_id", "status"),
        Index("ix_r30_f38_tenant_idem", "tenant_id", "idempotency_key"),
    )

    id: str = Field(primary_key=True, max_length=128)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(index=True, max_length=128)
    status: str = Field(default="ACTIVE", index=True, max_length=32)
    version: int = Field(default=1)
    workspace_name: str = Field(max_length=256)
    active_route: str = Field(default="/decks", max_length=128)
    dtcg_theme_version: str = Field(default="1.0.0", max_length=32)
    onboarding_completed_pct: float = Field(default=0.0)
    wcag_aa_verified: bool = Field(default=True)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    degraded_fallback_used: bool = Field(default=False)
    created_at: str = Field(max_length=64)
    updated_at: str = Field(max_length=64)


class RjGammaWebOnboardingStepF38(SQLModel, table=True):
    __tablename__ = "rj_gamma_web_onboarding_steps_f38"
    __table_args__ = (Index("ix_r30_f38_step_tenant_shell", "tenant_id", "shell_id"),)

    id: str = Field(primary_key=True, max_length=128)
    shell_id: str = Field(index=True, max_length=128)
    tenant_id: str = Field(index=True, max_length=128)
    step_key: str = Field(max_length=64)
    completed: bool = Field(default=False)
    created_at: str = Field(max_length=64)
