from datetime import datetime

from sqlalchemy import ForeignKey, Index, JSON
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models import utcnow


class ProgramRevision(Base):
    __tablename__ = "program_revisions"
    __table_args__ = (Index("ix_program_revision_owner_target", "user_id", "setting_id", "id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    setting_id: Mapped[int]
    setting_created_at: Mapped[datetime]
    observed_at: Mapped[datetime] = mapped_column(default=utcnow)
    metadata_json: Mapped[dict] = mapped_column(JSON)
