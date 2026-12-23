from datetime import datetime

from sqlalchemy import ForeignKey, JSON
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models import utcnow


class AssetRevision(Base):
    __tablename__ = "asset_revisions"
    __table_args__ = {"info": {"phase": "inventory"}}

    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id"), primary_key=True)
    version: Mapped[int] = mapped_column(default=0)
    group_name: Mapped[str] = mapped_column(default="")


class AssetBatch(Base):
    __tablename__ = "asset_batches"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    rows: Mapped[list[dict]] = mapped_column(JSON)
    applied_at: Mapped[datetime | None]
    undone_at: Mapped[datetime | None]
