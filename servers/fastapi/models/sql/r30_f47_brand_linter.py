"""SQLModel persistence tables for R30-F47 (Brand-Guardrail Linter & 1-Click Auto-Fix)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class BrandLintRunF47(SQLModel, table=True):
    """Normalized tenant-scoped DTCG brand-guardrail lint and auto-fix run."""

    __tablename__ = "rj_gamma_brand_lint_runs_f47"
    __table_args__ = (
        Index("ix_f47_lint_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f47_lint_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    idempotency_key: str = Field(max_length=128)
    deck_id: str = Field(max_length=64)
    dtcg_tokens_json: str = Field(default="{}")
    allowlist_json: str = Field(default="[]")
    drift_count_before: int = Field(default=0)
    drift_count_after: int = Field(default=0)
    auto_fix_applied: bool = Field(default=False)
    token_fix_pct: float = Field(default=100.0)
    status: str = Field(default="clean", max_length=32)
    version: int = Field(default=1)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class BrandLintFindingF47(SQLModel, table=True):
    """Immutable tenant-scoped finding emitted by a brand-guardrail lint run."""

    __tablename__ = "rj_gamma_brand_lint_findings_f47"
    __table_args__ = (
        Index("ix_f47_finding_tenant_run", "tenant_id", "run_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    run_id: str = Field(max_length=64)
    slide_id: str = Field(max_length=64)
    token_path: str = Field(max_length=128)
    found_value: str = Field(max_length=256)
    expected_value: str = Field(max_length=256)
    fixed: bool = Field(default=False)
    allowlisted: bool = Field(default=False)
    created_at: str = Field(max_length=40)
