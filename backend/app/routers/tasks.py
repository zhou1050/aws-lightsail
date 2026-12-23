from datetime import timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.asset_models import Asset
from app.database import SessionLocal, get_db
from app.deps import get_current_admin
from app.models import InstanceSetting, ServerOpsProfile, User, utcnow
from app.routers import assets, komari, maintenance, program_inventory, server_ops
from app.komari_models import KomariBinding
from app.services.task_queue import write_lock
from app.task_models import TaskItem, TaskJob, TaskWindow

router = APIRouter(prefix="/tasks", tags=["tasks"])


class Submission(BaseModel):
    request_key: str = Field(min_length=8, max_length=80, pattern=r"^[a-zA-Z0-9_-]+$")
    kind: Literal["diagnose", "asset_report", "asset_sync", "komari_refresh", "program_scan", "maintenance_check"]
    opens_at: AwareDatetime | None = None
    closes_at: AwareDatetime | None = None
    target_ids: list[int] = Field(default_factory=list, max_length=500)


class Retry(BaseModel):
    request_key: str = Field(min_length=8, max_length=80, pattern=r"^[a-zA-Z0-9_-]+$")


def owned(db, user_id, job_id):
    job = db.get(TaskJob, job_id)
    if job is None or job.user_id != user_id:
        raise HTTPException(404, "任务不存在")
    return job


def lock(db):
    try:
        write_lock(db)
    except OperationalError as exc:
        db.rollback()
        raise HTTPException(409, "任务数据库繁忙，请重试") from exc


def create_job(db, user, body, retry_of=None):
    ids = sorted(set(body.target_ids))
    if body.kind == "asset_sync":
        if ids:
            raise HTTPException(422, "同步任务无需选择设备")
        ids = [0]
    elif not ids or min(ids) < 1:
        raise HTTPException(422, "请选择有效设备")
    window = None
    if body.opens_at is not None or body.closes_at is not None:
        if body.kind != "maintenance_check" or not body.opens_at or not body.closes_at:
            raise HTTPException(422, "维护预约需要完整的时间窗口")
        if not timedelta(0) < body.closes_at - body.opens_at <= timedelta(days=1):
            raise HTTPException(422, "窗口时长须大于零且不超过一天")
        window = tuple(value.astimezone(timezone.utc).replace(tzinfo=None)
                       for value in (body.opens_at, body.closes_at))
    existing = db.scalar(select(TaskJob).where(TaskJob.user_id == user.id, TaskJob.request_key == body.request_key))
    if existing:
        if (existing.kind, existing.snapshot, existing.retry_of) != (body.kind, ids, retry_of):
            raise HTTPException(409, "此提交编号已用于另一任务")
        previous = db.get(TaskWindow, existing.id)
        if (None if previous is None else (previous.opens_at, previous.closes_at)) != window:
            raise HTTPException(409, "此提交编号已用于不同时间窗口")
        return {"id": existing.id}
    if window and body.closes_at <= utcnow():
        raise HTTPException(422, "窗口已经结束")
    if body.kind in ("diagnose", "program_scan", "maintenance_check"):
        targets = dict(db.execute(select(ServerOpsProfile.id, ServerOpsProfile.setting_id).join(InstanceSetting)
                                  .where(InstanceSetting.user_id == user.id, ServerOpsProfile.id.in_(ids))).all())
    elif body.kind == "komari_refresh":
        base = komari.configured_site()
        targets = dict(db.execute(select(Asset.id, Asset.setting_id).join(KomariBinding)
                                  .where(Asset.user_id == user.id, Asset.id.in_(ids), KomariBinding.site == base)).all())
    elif body.kind == "asset_report":
        targets = dict(db.execute(select(Asset.id, Asset.setting_id)
                                  .where(Asset.user_id == user.id, Asset.id.in_(ids))).all())
    else:
        targets = {0: 0}
    if targets.keys() != set(ids):
        raise HTTPException(404, "有设备不存在或无权访问")
    queued = db.scalar(select(func.count()).select_from(TaskItem).join(TaskJob).where(
        TaskJob.user_id == user.id, TaskItem.state.in_(("scheduled", "queued", "running"))))
    if queued + len(ids) > 1000:
        raise HTTPException(409, "待处理目标已达到上限")
    job = TaskJob(user_id=user.id, kind=body.kind, request_key=body.request_key, snapshot=ids, retry_of=retry_of)
    db.add(job)
    db.flush()
    job_id = job.id
    if window:
        db.add(TaskWindow(job_id=job_id, opens_at=window[0], closes_at=window[1]))
    db.add_all(TaskItem(job_id=job_id, target_id=target, state="scheduled" if window else "queued", resource=(
        f"asset-sync:{user.id}" if target == 0 else f"setting:{targets[target]}"
    )) for target in ids)
    db.commit()
    return {"id": job_id}


@router.post("")
def submit(body: Submission, user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    lock(db)
    return create_job(db, user, body)


def public_job(job, counts, window=None):
    return dict(id=job.id, kind=job.kind, created_at=job.created_at, counts=counts,
                total=len(job.snapshot), cancelled=job.cancelled, retry_of=job.retry_of,
                opens_at=window.opens_at.replace(tzinfo=timezone.utc) if window else None,
                closes_at=window.closes_at.replace(tzinfo=timezone.utc) if window else None)


@router.get("")
def jobs(user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    rows = db.scalars(select(TaskJob).where(TaskJob.user_id == user.id).order_by(TaskJob.id.desc()).limit(100)).all()
    counts = {}
    for job_id, state, count in db.execute(select(TaskItem.job_id, TaskItem.state, func.count())
            .where(TaskItem.job_id.in_([job.id for job in rows])).group_by(TaskItem.job_id, TaskItem.state)):
        counts.setdefault(job_id, {})[state] = count
    return [public_job(job, counts.get(job.id, {})) for job in rows]


def public_item(item):
    return dict(id=item.id, target_id=item.target_id, state=item.state, code=item.code,
                result=item.result, retryable=item.retryable, started_at=item.started_at, finished_at=item.finished_at)


@router.get("/{job_id}")
def detail(job_id: int, response: Response, page: int = Query(1, ge=1, le=100),
           user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    job = owned(db, user.id, job_id)
    counts = dict(db.execute(select(TaskItem.state, func.count()).where(TaskItem.job_id == job_id)
                             .group_by(TaskItem.state)).all())
    rows = db.scalars(select(TaskItem).where(TaskItem.job_id == job_id)
                      .order_by(TaskItem.id).offset((page - 1) * 50).limit(50)).all()
    return dict(public_job(job, counts, db.get(TaskWindow, job_id)), items=[public_item(row) for row in rows])


@router.get("/{job_id}/export")
def export(job_id: int, response: Response, user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    job = owned(db, user.id, job_id)
    response.headers["Content-Disposition"] = f'attachment; filename="task-{job_id}.json"'
    response.headers["Cache-Control"] = "no-store"
    items = db.scalars(select(TaskItem).where(TaskItem.job_id == job_id).order_by(TaskItem.id))
    return dict(public_job(job, {}, db.get(TaskWindow, job_id)), items=[public_item(item) for item in items])


@router.post("/{job_id}/cancel")
def cancel(job_id: int, user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    lock(db)
    job = owned(db, user.id, job_id)
    job.cancelled = True
    db.execute(update(TaskItem).where(TaskItem.job_id == job_id, TaskItem.state.in_(("scheduled", "queued")))
               .values(state="cancelled", code="cancelled_before_start", finished_at=utcnow()))
    db.commit()
    return {"id": job_id}


@router.post("/{job_id}/retry")
def retry(job_id: int, body: Retry, user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    lock(db)
    job = owned(db, user.id, job_id)
    pending = db.scalar(select(TaskItem.id).where(
        TaskItem.job_id == job_id, TaskItem.state.in_(("scheduled", "queued", "running"))).limit(1))
    if pending is not None:
        raise HTTPException(409, "任务尚未结束")
    ids = list(db.scalars(select(TaskItem.target_id).where(
        TaskItem.job_id == job_id, TaskItem.state == "failed", TaskItem.retryable.is_(True))))
    if not ids:
        raise HTTPException(409, "没有可重试的失败目标")
    window = db.get(TaskWindow, job_id)
    return create_job(db, user, Submission(kind=job.kind, request_key=body.request_key,
                      opens_at=window.opens_at.replace(tzinfo=timezone.utc) if window else None,
                      closes_at=window.closes_at.replace(tzinfo=timezone.utc) if window else None,
                      target_ids=ids if job.kind != "asset_sync" else []), retry_of=job_id)


def execute_job(claim):
    """Persist only fixed codes and small numeric/boolean summaries."""
    with SessionLocal() as db:
        user = db.get(User, claim.user_id)
        if user is None or not user.is_admin:
            return "failed", "permission_revoked", None, False
        if claim.kind == "asset_sync":
            try:
                result = assets.sync(user, db)
            except HTTPException as exc:
                if exc.status_code == 409:
                    return "failed", "busy", None, True
                raise
            return "succeeded", None, {"added": result["added"]}, False
        if claim.kind == "komari_refresh":
            return komari.refresh_asset(db, user, claim.target_id)
        if claim.kind == "asset_report":
            asset = db.get(Asset, claim.target_id)
            if asset is None or asset.user_id != user.id:
                return "failed", "target_missing", None, False
            live = db.scalar(select(InstanceSetting.id).where(
                InstanceSetting.id == asset.setting_id, InstanceSetting.user_id == user.id,
                InstanceSetting.created_at == asset.setting_created_at))
            return "succeeded", None, {"legacy_present": live is not None, "aws": asset.source == "aws"}, False
        if claim.kind == "maintenance_check":
            return maintenance.run_job(db, user, claim.target_id)
        if claim.kind == "program_scan":
            try:
                return program_inventory.scan_job(db, user, claim.target_id)
            except HTTPException as exc:
                if exc.status_code == 404:
                    return "failed", "target_missing", None, False
                raise
        if claim.kind == "diagnose":
            try:
                report = server_ops.execute(db, user, claim.target_id, notify=False)
            except HTTPException as exc:
                if exc.status_code == 409:
                    return "failed", "busy", None, True
                if exc.status_code == 404:
                    return "failed", "target_missing", None, False
                raise
            if report.get("ssh") != "ok":
                return "failed", "ssh_check_failed", None, True
            return "succeeded", None, {"services": len(report.get("units", [])),
                                      "certificates": len(report.get("certificates", [])),
                                      "alerts": len(report.get("alerts", []))}, False
        return "failed", "unsupported_task", None, False
