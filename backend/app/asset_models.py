"""Local inventory records. Legacy operational bindings retain their own authority."""
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import JSON, Numeric, CheckConstraint, ForeignKey, Index, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models import utcnow


class Asset(Base):
    __tablename__ = "assets"
    __table_args__ = (CheckConstraint("source IN ('aws', 'external')"), UniqueConstraint("setting_id", "setting_created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(index=True)
    # Deliberately retain this reference after a legacy record is deleted.
    setting_id: Mapped[int]
    setting_created_at: Mapped[datetime]
    source: Mapped[str]
    name: Mapped[str]
    region: Mapped[str]
    lifecycle: Mapped[str] = mapped_column(default="in_use")


class PanelRef(Base):
    __tablename__ = "panel_refs"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(unique=True)


class NodeRef(Base):
    __tablename__ = "node_refs"
    __table_args__ = (UniqueConstraint("panel_id", "node_type", "remote_id"), CheckConstraint("remote_id > 0"))

    id: Mapped[int] = mapped_column(primary_key=True)
    panel_id: Mapped[int] = mapped_column(ForeignKey("panel_refs.id"))
    node_type: Mapped[str]
    remote_id: Mapped[int]


class Binding(Base):
    __tablename__ = "asset_bindings"
    __table_args__ = (
        UniqueConstraint("node_id", "revision"),
        Index("uq_asset_binding_active", "node_id", unique=True, sqlite_where=text("ended_at IS NULL")),
        CheckConstraint("revision > 0"),
        CheckConstraint("ended_at IS NULL OR ended_at >= started_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id"), index=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("node_refs.id"))
    revision: Mapped[int] = mapped_column(default=1)
    source: Mapped[str] = mapped_column(default="legacy")
    started_at: Mapped[datetime] = mapped_column(default=utcnow)
    ended_at: Mapped[datetime | None]


class AssetRole(Base):
    __tablename__ = "asset_roles"
    __table_args__ = (CheckConstraint("role IN ('entry', 'relay', 'exit')"),)

    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id"), primary_key=True)
    role: Mapped[str] = mapped_column(primary_key=True)


class Line(Base):
    __tablename__ = "asset_lines"
    __table_args__ = (UniqueConstraint("user_id", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column()
    name: Mapped[str]


class PathRevision(Base):
    __tablename__ = "asset_path_revisions"
    __table_args__ = (
        UniqueConstraint("line_id", "path_key", "revision"),
        Index("uq_asset_path_active", "line_id", "path_key", unique=True, sqlite_where=text("ended_at IS NULL")),
        CheckConstraint("revision > 0"),
        CheckConstraint("ended_at IS NULL OR ended_at >= started_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    line_id: Mapped[int] = mapped_column(ForeignKey("asset_lines.id"))
    path_key: Mapped[str]
    revision: Mapped[int]
    started_at: Mapped[datetime] = mapped_column(default=utcnow)
    ended_at: Mapped[datetime | None]


class Hop(Base):
    __tablename__ = "asset_hops"
    __table_args__ = (
        UniqueConstraint("path_revision_id", "asset_id"),
        CheckConstraint("position >= 0 AND role IN ('entry', 'relay', 'exit')"),
    )

    path_revision_id: Mapped[int] = mapped_column(ForeignKey("asset_path_revisions.id"), primary_key=True)
    position: Mapped[int] = mapped_column(primary_key=True)
    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id"))
    role: Mapped[str]


class AssetBackfillProgress(Base):
    __tablename__ = "asset_backfill_progress"

    id: Mapped[int] = mapped_column(primary_key=True)
    last_setting_id: Mapped[int]


class AssetDetails(Base):
    __tablename__ = "asset_details"
    __table_args__ = {"info": {"phase": "inventory"}}

    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id"), primary_key=True)
    provider: Mapped[str]
    country: Mapped[str]
    expires_on: Mapped[date | None]
    monthly_cost: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    currency: Mapped[str]
    reset_day: Mapped[int | None]
    allowance_gb: Mapped[float | None]
    tags: Mapped[list[str]] = mapped_column(JSON)


for model in (Asset, PanelRef, NodeRef, Binding, AssetRole, Line, PathRevision, Hop, AssetBackfillProgress):
    model.__table__.info["phase"] = "inventory"


class AssetAddressHistory(Base):
    __tablename__ = "asset_address_history"
    __table_args__ = (
        UniqueConstraint("asset_id", "source", "observed_at", "address"),
        {"info": {"phase": "inventory"}},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id"), index=True)
    source: Mapped[str]
    address: Mapped[str]
    observed_at: Mapped[datetime]


class CtyunAssetRef(Base):
    __tablename__ = "ctyun_asset_refs"
    __table_args__ = {"info": {"phase": "inventory"}}

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    account: Mapped[str] = mapped_column(primary_key=True)
    region: Mapped[str] = mapped_column(primary_key=True)
    instance_id: Mapped[str] = mapped_column(primary_key=True)
    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id"), unique=True)
    cloud_status: Mapped[str | None]
    flavor: Mapped[str | None]
