"""SQLModel persistence tables for R30-F63 (Financial Waterfall, Mekko & Excel-to-Slide)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class FinancialChartModelF63(SQLModel, table=True):
    """Normalized tenant-scoped financial waterfall, Marimekko, or CAGR bridge chart model."""

    __tablename__ = "rj_gamma_financial_chart_models_f63"
    __table_args__ = (
        Index("ix_f63_chart_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f63_chart_tenant_status", "tenant_id", "status"),
        Index("ix_f63_chart_tenant_deck", "tenant_id", "deck_id", "slide_index"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    deck_id: str = Field(max_length=64)
    slide_index: int = Field(default=1)
    chart_type: str = Field(default="waterfall", max_length=32)
    currency_code: str = Field(default="USD", max_length=8)
    source_workbook_sha256: str = Field(max_length=64)
    series_payload_json: str = Field(default="[]")
    computed_total_value: float = Field(default=0.0)
    chart_xml_snippet: str = Field(default="")
    dependency_graph_json: str = Field(default="{}")
    integrity_hmac: str = Field(max_length=64)
    status: str = Field(default="compiled", max_length=32)
    version: int = Field(default=1)
    idempotency_key: str = Field(max_length=128)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class VarianceCalloutItemF63(SQLModel, table=True):
    """Child variance callout row linked to a FinancialChartModelF63 record."""

    __tablename__ = "rj_gamma_variance_callout_items_f63"
    __table_args__ = (
        Index("ix_f63_callout_tenant_model", "tenant_id", "chart_model_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    chart_model_id: str = Field(max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    label: str = Field(max_length=128)
    delta_amount: float = Field(default=0.0)
    delta_pct: float = Field(default=0.0)
    direction: str = Field(default="neutral", max_length=16)
    callout_text: str = Field(default="", max_length=512)
    created_at: str = Field(max_length=40)
