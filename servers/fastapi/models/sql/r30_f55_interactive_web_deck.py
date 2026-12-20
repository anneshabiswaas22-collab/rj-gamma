"""SQLModel persistence tables for R30-F55 (Interactive Web-Deck Runtime & Live Widgets)."""

from __future__ import annotations

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class InteractiveWebDeckF55(SQLModel, table=True):
    """Normalized tenant-scoped interactive web-deck runtime & live widget deck."""

    __tablename__ = "rj_gamma_interactive_web_decks_f55"
    __table_args__ = (
        Index("ix_f55_webdeck_tenant_idem", "tenant_id", "idempotency_key", unique=True),
        Index("ix_f55_webdeck_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    idempotency_key: str = Field(max_length=128)
    deck_id: str = Field(max_length=64)
    title: str = Field(max_length=160)
    sandbox_policy: str = Field(default="allow-scripts allow-same-origin", max_length=160)
    lcp_ms: float = Field(default=0.0)
    lcp_under_1200ms: bool = Field(default=True)
    static_png_fallback_ready: bool = Field(default=True)
    widget_count: int = Field(default=0)
    status: str = Field(default="published", max_length=32)
    version: int = Field(default=1)
    payload_hash: str = Field(max_length=64)
    audit_checksum: str = Field(max_length=64)
    created_by: str = Field(max_length=128)
    created_at: str = Field(max_length=40)
    updated_at: str = Field(max_length=40)


class WebDeckWidgetF55(SQLModel, table=True):
    """Sandboxed interactive live widget (ROI calculator, lead form, live poll) for R30-F55."""

    __tablename__ = "rj_gamma_web_deck_widgets_f55"
    __table_args__ = (
        Index("ix_f55_widget_tenant_deck", "tenant_id", "web_deck_id"),
    )

    id: str = Field(primary_key=True, max_length=64)
    tenant_id: str = Field(index=True, max_length=64)
    web_deck_id: str = Field(max_length=64)
    widget_type: str = Field(default="roi_calc", max_length=32)
    label: str = Field(max_length=128)
    config_json: str = Field(default="{}")
    sandboxed_iframe: bool = Field(default=True)
    static_png_sha256: str = Field(max_length=64)
    created_at: str = Field(max_length=40)
