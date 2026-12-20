"""Layer 1 SQLModel persistence models for R30-F35 (Self-Optimizing Autonomous Domain Agent v2)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class RjGammaAutonomousAgentRunsF35(SQLModel, table=True):
    __tablename__ = "rj_gamma_autonomous_agent_runs_f35"
    __table_args__ = (
        Index("ix_r30_f35_tenant_status", "tenant_id", "status"),
        Index("ix_r30_f35_tenant_idem", "tenant_id", "idempotency_key"),
    )

    id: str = Field(primary_key=True, max_length=128)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(index=True, max_length=128)
    status: str = Field(default="COMPLETED", index=True, max_length=32)
    version: int = Field(default=1)
    goal: str = Field(max_length=1024)
    model_profile: str = Field(max_length=64)
    max_steps: int = Field(default=6)
    steps_executed: int = Field(default=0)
    spinup_ms: float = Field(default=0.0)
    plan_json: str = Field(default="[]")
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    degraded_fallback_used: bool = Field(default=False)
    created_at: str = Field(max_length=64)
    updated_at: str = Field(max_length=64)


class RjGammaAutonomousAgentStepF35(SQLModel, table=True):
    __tablename__ = "rj_gamma_autonomous_agent_steps_f35"
    __table_args__ = (Index("ix_r30_f35_step_tenant_run", "tenant_id", "run_id"),)

    id: str = Field(primary_key=True, max_length=128)
    run_id: str = Field(index=True, max_length=128)
    tenant_id: str = Field(index=True, max_length=128)
    step_index: int = Field(default=0)
    node_id: str = Field(max_length=64)
    phase: str = Field(max_length=32)
    action_summary: str = Field(max_length=512)
    reward_score: float = Field(default=0.0)
    created_at: str = Field(max_length=64)
