from datetime import datetime

from sqlalchemy import ForeignKey, Index, JSON, text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class HealthIncident(Base):
    __tablename__ = "health_incidents"
    __table_args__ = (Index("uq_health_active", "asset_id", "category", unique=True,
                            sqlite_where=text("resolved_at IS NULL")),)

    id: Mapped[int] = mapped_column(primary_key=True)
    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id"), index=True)
    category: Mapped[str]
    evidence: Mapped[dict] = mapped_column(JSON)
    opened_at: Mapped[datetime]
    last_seen_at: Mapped[datetime]
    resolved_at: Mapped[datetime | None]
    muted: Mapped[bool]
    recovery_muted: Mapped[bool | None]


class HealthMaintenance(Base):
    __tablename__ = "health_maintenance"

    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id"), primary_key=True)
    until: Mapped[datetime]
