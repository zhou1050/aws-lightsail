from datetime import datetime

from sqlalchemy import ForeignKey, JSON
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class PanelInventorySnapshot(Base):
    __tablename__ = "panel_inventory_snapshots"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    panel_key: Mapped[str]
    started_at: Mapped[datetime]
    nodes: Mapped[list[dict]] = mapped_column(JSON)
