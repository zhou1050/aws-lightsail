from datetime import datetime

from sqlalchemy import ForeignKey, Index, JSON, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models import utcnow


class TaskJob(Base):
    __tablename__ = "task_jobs"
    __table_args__ = (UniqueConstraint("user_id", "request_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    request_key: Mapped[str]
    kind: Mapped[str]
    snapshot: Mapped[list[int]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    cancelled: Mapped[bool] = mapped_column(default=False)
    retry_of: Mapped[int | None]


class TaskItem(Base):
    __tablename__ = "task_items"
    __table_args__ = (UniqueConstraint("job_id", "target_id"), Index("ix_task_item_claim", "state", "id"))

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("task_jobs.id", ondelete="CASCADE"), index=True)
    target_id: Mapped[int]
    resource: Mapped[str] = mapped_column(index=True)
    state: Mapped[str] = mapped_column(default="queued")
    claim_token: Mapped[str | None]
    lease_until: Mapped[datetime | None]
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    code: Mapped[str | None]
    retryable: Mapped[bool] = mapped_column(default=False)
    result: Mapped[dict | None] = mapped_column(JSON, default=None)


class TaskWindow(Base):
    __tablename__ = "task_windows"

    job_id: Mapped[int] = mapped_column(ForeignKey("task_jobs.id", ondelete="CASCADE"), primary_key=True)
    opens_at: Mapped[datetime]
    closes_at: Mapped[datetime]
