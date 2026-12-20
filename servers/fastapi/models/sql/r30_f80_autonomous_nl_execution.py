"""SQLModel persistence tables for R30-F80 (Autonomous Natural-Language AI Execution Engine)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class NlExecutionPlanF80(SQLModel, table=True):
    """Normalized tenant-scoped natural-language autonomous execution plan."""

    __tablename__ = "rj_gamma_nl_execution_plans_f80"
    __table_args__ = (
        Index("ix_f80_plan_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f80_plan_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    idempotency_key: str = Field(max_length=128)
    prompt_summary: str = Field(max_length=240)
    risk_tier: str = Field(default="low", max_length=32)
    hitl_approved: bool = Field(default=False)
    step_count: int = Field(default=1)
    encrypted_context_b64: str = Field(max_length=4096)
    status: str = Field(default="planned", max_length=32)
    version: int = Field(default=1)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class NlExecutionStepF80(SQLModel, table=True):
    """Immutable append-only per-step execution ledger for R30-F80."""

    __tablename__ = "rj_gamma_nl_execution_steps_f80"
    __table_args__ = (
        Index("ix_f80_step_tenant_plan", "tenant_id", "plan_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    plan_id: str = Field(max_length=64)
    step_index: int = Field(default=0)
    action_type: str = Field(max_length=64)
    target_resource: str = Field(max_length=160)
    step_status: str = Field(default="queued", max_length=32)
    step_hmac: str = Field(max_length=64)
    created_at: str = Field(max_length=40)
