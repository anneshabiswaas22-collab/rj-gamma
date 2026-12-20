"""SQLModel persistence tables for R30-F60 (Native Mermaid, PlantUML & Arch-Diagram Blocks)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class ArchDiagramBlockF60(SQLModel, table=True):
    """Normalized tenant-scoped Mermaid/PlantUML vector architecture diagram block."""

    __tablename__ = "rj_gamma_arch_diagram_blocks_f60"
    __table_args__ = (
        Index("ix_f60_diagram_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f60_diagram_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    idempotency_key: str = Field(max_length=128)
    deck_id: str = Field(max_length=64)
    slide_index: int = Field(default=1)
    dialect: str = Field(default="mermaid", max_length=32)
    source_dsl: str = Field(default="")
    svg_sha256: str = Field(max_length=64)
    ooxml_vector_ready: bool = Field(default=True)
    node_count: int = Field(default=0)
    status: str = Field(default="rendered", max_length=32)
    version: int = Field(default=1)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class DiagramRenderArtifactF60(SQLModel, table=True):
    """Vector SVG & OOXML drawing artifact emitted for R30-F60 diagram blocks."""

    __tablename__ = "rj_gamma_diagram_render_artifacts_f60"
    __table_args__ = (
        Index("ix_f60_artifact_tenant_block", "tenant_id", "diagram_block_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    diagram_block_id: str = Field(max_length=64)
    export_format: str = Field(default="svg", max_length=32)
    artifact_sha256: str = Field(max_length=64)
    byte_size: int = Field(default=0)
    created_at: str = Field(max_length=40)
