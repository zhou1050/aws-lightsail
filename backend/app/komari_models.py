from datetime import datetime

from sqlalchemy import ForeignKey, JSON, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class KomariConnection(Base):
    __tablename__ = "komari_connection"
    id: Mapped[int] = mapped_column(primary_key=True)
    url: Mapped[str]
    key_encrypted: Mapped[str]


class KomariBinding(Base):
    __tablename__ = "komari_bindings"
    __table_args__ = (UniqueConstraint("site", "node_uuid"), {"info": {"phase": "inventory"}})

    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id"), primary_key=True)
    site: Mapped[str]
    node_uuid: Mapped[str]
    metrics: Mapped[dict | None] = mapped_column(JSON)
    error: Mapped[str | None]


class KomariEdge(Base):
    __tablename__ = "komari_edges"
    __table_args__ = {"info": {"phase": "inventory"}}

    source_id: Mapped[int] = mapped_column(ForeignKey("assets.id"), primary_key=True)
    target_id: Mapped[int] = mapped_column(ForeignKey("assets.id"), primary_key=True)
    site: Mapped[str]
    source_uuid: Mapped[str]
    task_id: Mapped[int]
    destination: Mapped[str]
    method: Mapped[str]
    interval: Mapped[int]
    since: Mapped[datetime]
