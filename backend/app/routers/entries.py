from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_user
from app.config import get_settings
from app.models import EntryPoint, EntryPoolConfig, EntryProbeLog, InstanceSetting, User
from app.schemas import (
    EntryPointCreate,
    EntryPointOut,
    EntryPointUpdate,
    EntryPoolConfigOut,
    EntryPoolConfigUpdate,
    EntryProbeLogOut,
)
from app.services.entry_points import add_log, probe_entry
from app.services import dnsmgr

router = APIRouter(prefix="/entries", tags=["entries"])


def _owned_entry(db: Session, user_id: int, entry_id: int) -> EntryPoint:
    entry = (
        db.query(EntryPoint)
        .filter(EntryPoint.id == entry_id, EntryPoint.user_id == user_id)
        .first()
    )
    if not entry:
        raise HTTPException(status_code=404, detail="入口不存在")
    return entry


def _prepare_entry_values(
    values: dict,
    current: EntryPoint | None = None,
) -> dict:
    mode = values.get(
        "management_mode",
        getattr(current, "management_mode", "direct") if current else "direct",
    )
    if mode == "dns":
        domain_id = values.get(
            "dnsmgr_domain_id", getattr(current, "dnsmgr_domain_id", None)
        )
        record_id = values.get(
            "dnsmgr_record_id", getattr(current, "dnsmgr_record_id", None)
        )
        if not domain_id or not record_id:
            raise HTTPException(status_code=400, detail="DNS 托管入口必须选择域名和 A 记录")
        try:
            binding = dnsmgr.resolve_binding(int(domain_id), str(record_id))
        except dnsmgr.DnsmgrError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        values["management_mode"] = "dns"
        values["dnsmgr_domain_id"] = int(domain_id)
        values["dnsmgr_record_id"] = str(record_id)
        # Host is derived from the selected record, never trusted from a manual DNS-mode input.
        values["host"] = binding["host"]
        return values

    if (
        current
        and getattr(current, "management_mode", "direct") == "dns"
        and "management_mode" in values
        and "host" not in values
    ):
        raise HTTPException(status_code=400, detail="切换为直连模式时必须填写 Host")
    values["management_mode"] = "direct"
    values["dnsmgr_domain_id"] = None
    values["dnsmgr_record_id"] = None
    return values


@router.get("", response_model=list[EntryPointOut])
def list_entries(
    user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> list[EntryPoint]:
    return (
        db.query(EntryPoint)
        .filter(EntryPoint.user_id == user.id)
        .order_by(EntryPoint.name.asc(), EntryPoint.id.asc())
        .all()
    )


@router.get("/logs", response_model=list[EntryProbeLogOut])
def list_entry_logs(
    entry_id: int | None = Query(None, ge=1),
    event: str | None = Query(None),
    level: str | None = Query(None),
    limit: int = Query(100, ge=1, le=500),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[EntryProbeLogOut]:
    owned_ids = db.query(EntryPoint.id).filter(EntryPoint.user_id == user.id)
    query = db.query(EntryProbeLog).filter(
        (EntryProbeLog.entry_id.in_(owned_ids))
        | (
            (EntryProbeLog.entry_id.is_(None))
            & EntryProbeLog.summary.like(f"user#{user.id} %")
        )
    )
    if entry_id is not None:
        _owned_entry(db, user.id, entry_id)
        query = query.filter(EntryProbeLog.entry_id == entry_id)
    if event:
        query = query.filter(EntryProbeLog.event == event)
    if level:
        query = query.filter(EntryProbeLog.level == level)
    rows = query.order_by(EntryProbeLog.created_at.desc()).limit(limit).all()
    names = {
        entry.id: entry.name
        for entry in db.query(EntryPoint).filter(EntryPoint.user_id == user.id).all()
    }
    return [
        EntryProbeLogOut(
            id=row.id,
            entry_id=row.entry_id,
            entry_name=names.get(row.entry_id),
            event=row.event,
            level=row.level,
            summary=row.summary,
            created_at=row.created_at,
        )
        for row in rows
    ]


@router.get("/settings", response_model=EntryPoolConfigOut)
def get_entry_settings(
    user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> EntryPoolConfigOut:
    row = db.query(EntryPoolConfig).filter(EntryPoolConfig.id == 1).first()
    return EntryPoolConfigOut(
        log_retention_hours=(
            int(row.log_retention_hours)
            if row
            else int(get_settings().entry_log_retention_hours or 72)
        ),
        updated_at=row.updated_at if row else None,
    )


@router.put("/settings", response_model=EntryPoolConfigOut)
def update_entry_settings(
    body: EntryPoolConfigUpdate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> EntryPoolConfigOut:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="只有管理员可以修改入口池全局设置")
    row = db.query(EntryPoolConfig).filter(EntryPoolConfig.id == 1).first()
    if not row:
        row = EntryPoolConfig(id=1)
        db.add(row)
    row.log_retention_hours = int(body.log_retention_hours)
    db.commit()
    db.refresh(row)
    return EntryPoolConfigOut(
        log_retention_hours=row.log_retention_hours,
        updated_at=row.updated_at,
    )


@router.post("", response_model=EntryPointOut)
def create_entry(
    body: EntryPointCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> EntryPoint:
    values = _prepare_entry_values(body.model_dump())
    entry = EntryPoint(user_id=user.id, **values)
    db.add(entry)
    db.flush()
    add_log(db, entry.id, "entry_added", "info", f"新增入口 {entry.name} ({entry.host}:{entry.service_port})")
    probe_entry(db, entry)
    db.commit()
    db.refresh(entry)
    return entry


@router.put("/{entry_id}", response_model=EntryPointOut)
def update_entry(
    entry_id: int,
    body: EntryPointUpdate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> EntryPoint:
    entry = _owned_entry(db, user.id, entry_id)
    values = _prepare_entry_values(
        body.model_dump(exclude_unset=True), current=entry
    )
    for field, value in values.items():
        if field in {"name", "host", "service_port", "transport"} and value is None:
            raise HTTPException(status_code=400, detail=f"{field} 不能为空")
        setattr(entry, field, value.strip() if isinstance(value, str) else value)
    probe_entry(db, entry)
    db.commit()
    db.refresh(entry)
    return entry


@router.post("/{entry_id}/probe", response_model=EntryPointOut)
def probe_one_entry(
    entry_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> EntryPoint:
    entry = _owned_entry(db, user.id, entry_id)
    probe_entry(db, entry)
    db.commit()
    db.refresh(entry)
    return entry


@router.delete("/{entry_id}")
def delete_entry(
    entry_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    entry = _owned_entry(db, user.id, entry_id)
    active = (
        db.query(InstanceSetting)
        .filter(
            InstanceSetting.user_id == user.id,
            InstanceSetting.active_entry_id == entry.id,
        )
        .first()
    )
    if active:
        raise HTTPException(
            status_code=409,
            detail=f"入口正在被 {active.region}/{active.instance_name} 使用，请先切换当前入口",
        )
    add_log(
        db,
        None,
        "entry_removed",
        "info",
        f"user#{user.id} 删除入口 {entry.name} ({entry.host}:{entry.service_port})",
    )
    db.delete(entry)
    db.commit()
    return {"message": "入口已删除"}
