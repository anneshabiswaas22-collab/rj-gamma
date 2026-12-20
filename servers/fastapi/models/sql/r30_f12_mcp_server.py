"""Layer 1 SQLModel entities for R30-F12 (Typed MCP Server & Tool-Schema Contract)."""

from __future__ import annotations

from sqlalchemy import Index, UniqueConstraint
from sqlmodel import Field, SQLModel


class RjGammaMcpToolInvocationF12(SQLModel, table=True):
    """Primary persisted MCP tool invocation record for R30-F12."""

    __tablename__ = "rj_gamma_mcp_tool_invocations_f12"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_f12_tenant_idem"),
        Index("ix_f12_tenant_status", "tenant_id", "status"),
        Index("ix_f12_tenant_approval", "tenant_id", "approval_state"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    idempotency_key: str = Field(max_length=128)
    request_hash: str = Field(max_length=64)
    status: str = Field(default="PENDING_APPROVAL", max_length=32)
    version: int = Field(default=1)
    tool_name: str = Field(index=True, max_length=128)
    approval_state: str = Field(default="NOT_REQUIRED", max_length=32)
    payload_json: str
    audit_checksum: str = Field(max_length=64)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class RjGammaMcpToolSchemaF12(SQLModel, table=True):
    """Child schema snapshot bound to an MCP tool invocation for R30-F12."""

    __tablename__ = "rj_gamma_mcp_tool_schemas_f12"
    __table_args__ = (
        Index("ix_f12_schema_invocation", "invocation_id", "tenant_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    invocation_id: str = Field(index=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=128)
    tool_name: str = Field(max_length=128)
    schema_digest: str = Field(max_length=64)
    required_capability: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
