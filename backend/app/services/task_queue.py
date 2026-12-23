"""Durable, bounded queue for explicitly registered administrative operations."""
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import timedelta
from time import monotonic
from uuid import uuid4

from sqlalchemy import exists, func, select, text, update
from sqlalchemy.orm import aliased

from app.models import utcnow
from app.task_models import TaskItem, TaskJob, TaskWindow

logger = logging.getLogger(__name__)
DEFAULT_PARALLELISM = 4
LEASE = timedelta(seconds=90)


@dataclass(frozen=True)
class Claim:
    item_id: int
    token: str
    user_id: int
    kind: str
    target_id: int


def write_lock(db):
    db.execute(text("BEGIN IMMEDIATE"))


def claim_next(session_factory, parallelism=DEFAULT_PARALLELISM) -> Claim | None:
    with session_factory() as db, db.begin():
        now = utcnow()
        available = db.scalar(select(TaskItem.id).where(
            (TaskItem.state == "queued") |
            ((TaskItem.state == "scheduled") & exists(select(TaskWindow.job_id).where(
                TaskWindow.job_id == TaskItem.job_id, TaskWindow.opens_at <= now))) |
            ((TaskItem.state == "running") & (TaskItem.lease_until <= now))
        ).limit(1))
        if available is None:
            return None
        write_lock(db)
        now = utcnow()
        db.execute(update(TaskItem).where(TaskItem.state == "running", TaskItem.lease_until <= now).values(
            state="unknown", code="lease_expired", finished_at=now, claim_token=None, lease_until=None,
        ))
        db.execute(update(TaskItem).where(TaskItem.state == "scheduled", TaskItem.job_id.in_(
            select(TaskWindow.job_id).where(TaskWindow.closes_at <= now)
        )).values(state="cancelled", code="window_expired", finished_at=now))
        active = aliased(TaskItem)
        if db.scalar(select(func.count()).select_from(TaskItem).where(TaskItem.state == "running")) >= parallelism:
            return None
        pair = db.execute(select(TaskItem, TaskJob).join(TaskJob).where(
            TaskJob.cancelled.is_(False),
            (TaskItem.state == "queued") | ((TaskItem.state == "scheduled") & exists(
                select(TaskWindow.job_id).where(TaskWindow.job_id == TaskItem.job_id,
                                               TaskWindow.opens_at <= now, TaskWindow.closes_at > now))),
            ~exists(select(active.id).where(active.resource == TaskItem.resource, active.state == "running")),
        ).order_by(TaskItem.id).limit(1)).first()
        if pair is None:
            return None
        item, job = pair
        item.state = "running"
        item.started_at = now
        item.claim_token = uuid4().hex
        item.lease_until = now + LEASE
        return Claim(item.id, item.claim_token, job.user_id, job.kind, item.target_id)


def claim_condition(claim):
    return (TaskItem.id == claim.item_id, TaskItem.state == "running", TaskItem.claim_token == claim.token)


def renew(session_factory, claims):
    if not claims:
        return
    with session_factory() as db, db.begin():
        now = utcnow()
        for claim in claims:
            db.execute(update(TaskItem).where(*claim_condition(claim), TaskItem.lease_until > now)
                       .values(lease_until=now + LEASE))


def finish(session_factory, claim, state, code=None, result=None, retryable=False):
    with session_factory() as db, db.begin():
        now = utcnow()
        db.execute(update(TaskItem).where(*claim_condition(claim), TaskItem.lease_until > now).values(
            state=state, code=code, result=result, retryable=retryable, finished_at=now,
            claim_token=None, lease_until=None,
        ))


class TaskWorker:
    def __init__(self, session_factory, handler, parallelism=DEFAULT_PARALLELISM):
        self.sessions = session_factory
        self.handler = handler
        self.parallelism = parallelism
        self.stopping = threading.Event()
        self.wake = threading.Event()
        self.thread = threading.Thread(target=self.run, name="nodekeeper-task-dispatcher", daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        self.stopping.set()
        self.wake.set()

    def run(self):
        active = {}
        next_renewal = monotonic()
        with ThreadPoolExecutor(max_workers=self.parallelism, thread_name_prefix="nodekeeper-task") as pool:
            while not self.stopping.is_set() or active:
                self.wake.clear()
                for future in list(active):
                    if future.done():
                        claim = active[future]
                        try:
                            finish(self.sessions, claim, *future.result())
                            active.pop(future)
                        except Exception:
                            logger.warning("Background task completion deferred for item %s", claim.item_id)
                try:
                    now = monotonic()
                    if now >= next_renewal:
                        renew(self.sessions, active.values())
                        next_renewal = now + 15
                    while not self.stopping.is_set() and len(active) < self.parallelism:
                        claim = claim_next(self.sessions, self.parallelism)
                        if claim is None:
                            break
                        future = pool.submit(self.execute, claim)
                        active[future] = claim
                        future.add_done_callback(lambda _: self.wake.set())
                except Exception:
                    logger.warning("Background task dispatcher will retry")
                if not self.stopping.is_set() or active:
                    self.wake.wait(1)

    def execute(self, claim):
        try:
            return self.handler(claim)
        except Exception:
            logger.warning("Background task item %s raised an unexpected error", claim.item_id)
            return "unknown", "execution_unconfirmed", None, False
