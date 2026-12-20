"""Layer 1 SQLModel entities for R30-F23 (R37 Embedded Analytics & Executive Dashboards)."""

from __future__ import annotations

from sqlalchemy import Index, UniqueConstraint
from sqlmodel import Field, SQLModel


class RjGammaExecDashboardF23(SQLModel, table=True):
    """Normalized executive dashboard record for R30-F23."""

    __tablename__ = "rj_gamma_exec_dashboards_f23"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_f23_tenant_idem"),
        Index("ix_f23_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(max_length=128)
    request_hash: str = Field(max_length=64)
    status: str = Field(default="ACTIVE", max_length=32)
    version: int = Field(default=1)
    dashboard_name: str = Field(max_length=200)
    embed_token_hmac: str = Field(default="", max_length=128)
    payload_json: str
    audit_checksum: str = Field(max_length=64)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class RjGammaDashboardWidgetF23(SQLModel, table=True):
    """Dashboard widget DAG node belonging to an executive dashboard."""

    __tablename__ = "rj_gamma_dashboard_widgets_f23"
    __table_args__ = (
        UniqueConstraint("dashboard_id", "widget_key", name="uq_f23_dash_widget_key"),
        Index("ix_f23_widget_tenant_dash", "tenant_id", "dashboard_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    dashboard_id: str = Field(index=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    widget_key: str = Field(max_length=128)
    metric_type: str = Field(max_length=64)
    depends_on_json: str = Field(default="[]")
    config_json: str = Field(default="{}")
    created_at: str = Field(max_length=40)
