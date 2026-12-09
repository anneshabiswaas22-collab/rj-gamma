from datetime import datetime
from typing import Optional
import uuid

from sqlalchemy import JSON, Boolean, Column, DateTime, ForeignKey, Integer, String
from sqlmodel import Field, SQLModel

from utils.datetime_utils import get_current_utc_datetime


class BillingPlan(SQLModel, table=True):
    """Subscription or credit plan offered by RJ Gamma."""

    __tablename__ = "billing_plans"

    id: uuid.UUID = Field(primary_key=True, default_factory=uuid.uuid4)
    slug: str = Field(
        sa_column=Column(String(64), unique=True, nullable=False, index=True)
    )
    name: str = Field(sa_column=Column(String(128), nullable=False))
    monthly_credits: int = Field(sa_column=Column(Integer, nullable=False, default=30))
    price_inr: int = Field(sa_column=Column(Integer, nullable=False, default=0))
    price_usd: int = Field(sa_column=Column(Integer, nullable=False, default=0))
    razorpay_plan_id: Optional[str] = Field(
        default=None, sa_column=Column(String(128), nullable=True)
    )
    stripe_price_id: Optional[str] = Field(
        default=None, sa_column=Column(String(128), nullable=True)
    )
    is_active: bool = Field(
        default=True, sa_column=Column(Boolean, nullable=False, default=True)
    )
    created_at: datetime = Field(
        sa_column=Column(
            DateTime(timezone=True),
            nullable=False,
            default=get_current_utc_datetime,
        )
    )


class UserSubscription(SQLModel, table=True):
    """Tracks the active billing plan for an RJ Gamma user."""

    __tablename__ = "user_subscriptions"

    id: uuid.UUID = Field(primary_key=True, default_factory=uuid.uuid4)
    user_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("user.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
            index=True,
        )
    )
    plan_slug: str = Field(
        default="free", sa_column=Column(String(64), nullable=False, index=True)
    )
    provider: str = Field(
        default="free", sa_column=Column(String(32), nullable=False)
    )
    external_subscription_id: Optional[str] = Field(
        default=None, sa_column=Column(String(128), nullable=True, index=True)
    )
    status: str = Field(
        default="active", sa_column=Column(String(32), nullable=False)
    )
    current_period_end: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    created_at: datetime = Field(
        sa_column=Column(
            DateTime(timezone=True),
            nullable=False,
            default=get_current_utc_datetime,
        )
    )
    updated_at: datetime = Field(
        sa_column=Column(
            DateTime(timezone=True),
            nullable=False,
            default=get_current_utc_datetime,
            onupdate=get_current_utc_datetime,
        )
    )


class CreditLedgerEntry(SQLModel, table=True):
    """Append-only credit ledger with idempotency keys for payment webhooks."""

    __tablename__ = "credit_ledger_entries"

    id: uuid.UUID = Field(primary_key=True, default_factory=uuid.uuid4)
    user_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("user.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    delta: int = Field(sa_column=Column(Integer, nullable=False))
    reason: str = Field(sa_column=Column(String(64), nullable=False, index=True))
    external_event_id: Optional[str] = Field(
        default=None,
        sa_column=Column(String(191), unique=True, nullable=True, index=True),
    )
    metadata_json: Optional[dict] = Field(
        default=None, sa_column=Column(JSON, nullable=True)
    )
    created_at: datetime = Field(
        sa_column=Column(
            DateTime(timezone=True),
            nullable=False,
            default=get_current_utc_datetime,
        )
    )
