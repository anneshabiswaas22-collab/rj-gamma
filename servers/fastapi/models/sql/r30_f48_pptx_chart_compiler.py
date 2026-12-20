"""SQLModel persistence tables for R30-F48 (Native Editable PPTX <c:chart> XML Compiler)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class PptxChartCompileF48(SQLModel, table=True):
    """Normalized tenant-scoped PPTX <c:chart> XML compilation record."""

    __tablename__ = "rj_gamma_pptx_chart_compiles_f48"
    __table_args__ = (
        Index("ix_f48_chart_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f48_chart_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    idempotency_key: str = Field(max_length=128)
    deck_id: str = Field(max_length=64)
    slide_id: str = Field(max_length=64)
    chart_type: str = Field(default="bar", max_length=32)
    native_ooxml_editable: bool = Field(default=True)
    svg_fallback_used: bool = Field(default=False)
    chart_xml_sha256: str = Field(max_length=64)
    embedded_xlsx_sha256: str = Field(max_length=64)
    compiled_xml_snippet: str = Field(default="")
    status: str = Field(default="compiled", max_length=32)
    version: int = Field(default=1)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class PptxChartSeriesF48(SQLModel, table=True):
    """Normalized series rows linked to a PPTX chart compilation."""

    __tablename__ = "rj_gamma_pptx_chart_series_f48"
    __table_args__ = (
        Index("ix_f48_series_tenant_compile", "tenant_id", "compile_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    compile_id: str = Field(max_length=64)
    series_name: str = Field(max_length=128)
    categories_json: str = Field(default="[]")
    values_json: str = Field(default="[]")
    created_at: str = Field(max_length=40)
