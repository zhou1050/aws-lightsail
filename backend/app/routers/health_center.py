from datetime import timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import and_, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.asset_models import Asset, Hop, Line, PathRevision
from app.config import get_settings
from app.database import SessionLocal, get_db
from app.deps import get_current_admin
from app.health_models import HealthIncident, HealthMaintenance
from app.komari_models import KomariBinding
from app.models import InstanceSetting, ServerOpsProfile, User, utcnow
from app.panel_inventory_models import PanelInventorySnapshot
from app.program_models import ProgramRevision
from app.routers.panel_inventory import panel_identity
from app.services import health, komari, notifications, xiaov2board
from app.services.task_queue import write_lock

router = APIRouter(prefix="/health-center", tags=["health-center"])


class Window(BaseModel):
    minutes: int = Field(ge=0, le=10080)


def iso(value):
    return value.replace(tzinfo=timezone.utc).isoformat() if value else None


def acquire_write_lock(db: Session):
    try:
        write_lock(db)
    except OperationalError as exc:
        db.rollback()
        raise HTTPException(409, "故障档案正在更新，请稍后刷新") from exc


def collect(db, user_id, now):
    panel = db.get(PanelInventorySnapshot, user_id)
    if panel:
        try:
            config = xiaov2board.runtime_config()
            if not config.configured or panel_identity(config) != panel.panel_key:
                panel = None
        except xiaov2board.Xiaov2boardError:
            panel = None
    panel_nodes = {(item["type"], item["id"]): item for item in panel.nodes} if panel else {}
    try:
        monitor = komari.site()
    except komari.KomariError:
        monitor = None
    latest_program = select(ProgramRevision.id).where(
        ProgramRevision.user_id == Asset.user_id, ProgramRevision.setting_id == Asset.setting_id,
        ProgramRevision.setting_created_at == Asset.setting_created_at
    ).correlate(Asset).order_by(ProgramRevision.id.desc()).limit(1).scalar_subquery()
    paths = {}
    for asset_id, line, path, revision in db.execute(select(Hop.asset_id, Line.name, PathRevision.path_key, PathRevision.id)
            .select_from(Hop).join(PathRevision, Hop.path_revision_id == PathRevision.id)
            .join(Line, PathRevision.line_id == Line.id).where(Line.user_id == user_id, PathRevision.ended_at.is_(None))):
        paths.setdefault(asset_id, []).append(dict(line=line, path=path, id=revision))
    rows = db.execute(select(Asset, InstanceSetting, ServerOpsProfile, KomariBinding, ProgramRevision, HealthMaintenance)
        .outerjoin(InstanceSetting, and_(InstanceSetting.id == Asset.setting_id,
                   InstanceSetting.created_at == Asset.setting_created_at, InstanceSetting.user_id == Asset.user_id))
        .outerjoin(ServerOpsProfile, ServerOpsProfile.setting_id == InstanceSetting.id)
        .outerjoin(KomariBinding, and_(KomariBinding.asset_id == Asset.id, KomariBinding.site == monitor))
        .outerjoin(ProgramRevision, ProgramRevision.id == latest_program)
        .outerjoin(HealthMaintenance, HealthMaintenance.asset_id == Asset.id)
        .where(Asset.user_id == user_id))
    result = []
    for asset, setting, profile, metrics, program, maintenance in rows:
        node = (setting.xiaov2board_node_type, setting.xiaov2board_node_id) if setting else (None, None)
        checks = health.observations(now, profile, metrics, program, panel_nodes.get(node),
                                    panel.started_at if panel else None, bool(node[0] and node[1]))
        result.append(dict(id=asset.id, name=setting.instance_name if setting else asset.name, source=asset.source,
                           region=setting.region if setting else asset.region,
                           credential_id=setting.credential_id if setting else None,
                           profile_id=profile.id if profile else None, checks=checks,
                           node=node if node[0] and node[1] else None, paths=paths.get(asset.id, []),
                           maintenance_until=iso(maintenance.until) if maintenance else None))
    return result


@router.get("")
def overview(response: Response, user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    now = utcnow()
    assets = collect(db, user.id, now)
    scoped = select(HealthIncident).join(Asset).where(Asset.user_id == user.id).order_by(HealthIncident.id.desc())
    incidents = db.scalars(scoped.where(HealthIncident.resolved_at.is_(None))).all()
    incidents.extend(db.scalars(scoped.where(HealthIncident.resolved_at.is_not(None)).limit(200)))
    return {"assets": assets, "enabled": get_settings().health_rules_enabled,
            "incidents": [dict(id=i.id, asset_id=i.asset_id, category=i.category, evidence=i.evidence,
                               opened_at=iso(i.opened_at), last_seen_at=iso(i.last_seen_at), resolved_at=iso(i.resolved_at),
                               muted=i.muted, recovery_muted=i.recovery_muted) for i in incidents]}


@router.post("/evaluate")
def evaluate(user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    if not get_settings().health_rules_enabled:
        raise HTTPException(409, "故障规则已暂停")
    user_id = user.id
    now = utcnow()
    acquire_write_lock(db)
    rows = collect(db, user_id, now)
    changes = []
    for row in rows:
        for category, state in health.reconcile(db, row["id"], row["checks"], now):
            changes.append({"asset_id": row["id"], "category": category, "transition": state})
    db.commit()
    if changes and get_settings().health_notifications_enabled:
        opened = sum(item["transition"] == "opened" for item in changes)
        notifications.send_notification("health_incidents", "健康与故障中心",
                                        f"新增 {opened} 项，恢复 {len(changes) - opened} 项",
                                        {"changes": changes[:50], "total": len(changes)})
    return {"evaluated": len(rows)}


def evaluate_scheduled():
    if not get_settings().health_rules_enabled:
        return
    with SessionLocal() as db:
        user_ids = list(db.scalars(select(User.id).where(User.is_admin.is_(True))))
    for user_id in user_ids:
        with SessionLocal() as db:
            evaluate(User(id=user_id), db)


@router.put("/{asset_id}/maintenance")
def maintenance(asset_id: int, body: Window, user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    acquire_write_lock(db)
    asset = db.get(Asset, asset_id)
    if not asset or asset.user_id != user.id:
        raise HTTPException(404, "资产不存在")
    row = db.get(HealthMaintenance, asset_id)
    until = utcnow() + timedelta(minutes=body.minutes)
    if body.minutes:
        db.merge(HealthMaintenance(asset_id=asset_id, until=until))
    elif row:
        db.delete(row)
    db.commit()
    return {"until": iso(until) if body.minutes else None}
