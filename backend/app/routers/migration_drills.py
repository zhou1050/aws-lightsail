"""Local-only maintenance planning and simulated checkpoints."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.asset_models import Asset, AssetDetails, Hop, Line, PathRevision
from app.database import get_db
from app.deps import get_current_admin
from app.komari_models import KomariBinding
from app.migration_models import MigrationDrill
from app.models import User, utcnow
from app.program_models import ProgramRevision
from app.routers.assets import commit, lock_inventory
from app.services import health, komari
from app.services.asset_inventory import read_assets

router = APIRouter(prefix="/migration-drills", tags=["migration-drills"])
Lifecycle = Literal["pending_enrollment", "pending_setup", "idle", "in_use", "maintenance",
                    "traffic_exhausted", "failed", "pending_retirement", "retired"]


class Status(BaseModel):
    expected: Lifecycle
    lifecycle: Lifecycle


class Plan(BaseModel):
    request_key: str = Field(min_length=8, max_length=80, pattern=r"^[a-zA-Z0-9_-]+$")
    source_id: int = Field(gt=0)
    target_id: int = Field(gt=0)
    ram_mib: int = Field(gt=0, le=10**8)
    disk_mib: int = Field(gt=0, le=10**9)
    backup_ref: str = Field("", max_length=128)
    opens_at: AwareDatetime
    closes_at: AwareDatetime
    scenario: Literal["normal", "target_fails", "cutover_fails"] = "normal"


def owned(db, user_id, asset_id):
    asset = db.get(Asset, asset_id)
    if asset is None or asset.user_id != user_id:
        raise HTTPException(404, "资产不存在")
    return asset


@router.get("/pool")
def pool(user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    rows = db.execute(select(Asset, AssetDetails).outerjoin(AssetDetails)
                      .where(Asset.user_id == user.id).order_by(Asset.name, Asset.id))
    return [dict(id=a.id, name=a.name, region=a.region, source=a.source, lifecycle=a.lifecycle,
                 provider=d.provider if d else "") for a, d in rows]


@router.put("/pool/{asset_id}")
def set_status(asset_id: int, body: Status, user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    lock_inventory(db)
    asset = owned(db, user.id, asset_id)
    if asset.lifecycle != body.expected:
        raise HTTPException(409, "资产状态已变化")
    asset.lifecycle = body.lifecycle
    commit(db)
    return {"id": asset_id, "lifecycle": asset.lifecycle}


def version(db, asset):
    revision = db.scalar(select(ProgramRevision).where(
        ProgramRevision.user_id == asset.user_id, ProgramRevision.setting_id == asset.setting_id,
        ProgramRevision.setting_created_at == asset.setting_created_at).order_by(ProgramRevision.id.desc()).limit(1))
    if not revision or not health.fresh(revision.observed_at, utcnow()):
        return None
    return {"revision": revision.id, **{key: revision.metadata_json.get(key) for key in ("system", "architecture", "os")}}


def simulate(db, user_id, src, dst, body):
    archive = {row["asset_id"]: row for row in read_assets(db, user_id)}
    relations = {}
    incomplete_bindings = set()
    for asset in (src, dst):
        row = archive[asset.id]
        nodes = {(kind, number) for _, kind, number in row["bindings"]}
        if row["legacy_node"]:
            if row["legacy_node"][0]:
                nodes.add(tuple(row["legacy_node"]))
            else:
                incomplete_bindings.add(asset.id)
        relations[asset.id] = [list(node) for node in sorted(nodes)]
    paths = list(db.execute(select(Line.name, PathRevision.path_key, PathRevision.revision, Hop.asset_id)
                            .select_from(Line).join(PathRevision, PathRevision.line_id == Line.id)
                            .join(Hop, Hop.path_revision_id == PathRevision.id).where(
                                Line.user_id == user_id, PathRevision.ended_at.is_(None),
                                Hop.asset_id.in_([src.id, dst.id]))).tuples())
    source_env, target_env = version(db, src), version(db, dst)
    architectures = [(data or {}).get("architecture") for data in (source_env, target_env)]
    monitor = db.get(KomariBinding, dst.id)
    metrics = {}
    try:
        if (monitor and monitor.site == komari.site() and not monitor.error and
                health.fresh((monitor.metrics or {}).get("sample_at"), utcnow())):
            metrics = monitor.metrics
    except komari.KomariError:
        pass
    capacity = {}
    for key, minimum in (("ram", body.ram_mib), ("disk", body.disk_mib)):
        total, used = metrics.get(key + "_total"), metrics.get(key + "_used")
        free = max(0, (total - used) // (1024**2)) if isinstance(total, (int, float)) and isinstance(used, (int, float)) else None
        capacity[key] = dict(required_mib=minimum, available_mib=free,
                             status="unknown" if free is None else "insufficient" if free < minimum else "ok")
    checks = {
        "source_registered": "ok" if archive[src.id]["legacy_present"] else "blocked",
        "target_registered": "ok" if archive[dst.id]["legacy_present"] else "blocked",
        "target_idle": "ok" if dst.lifecycle == "idle" else "blocked",
        "target_dependencies": "blocked" if relations[dst.id] or any(row[3] == dst.id for row in paths) else "ok",
        "binding_identity": "unknown" if incomplete_bindings else "ok",
        "architecture": "unknown" if not all(architectures) else "ok" if architectures[0] == architectures[1] else "blocked",
        "backup_reference": "recorded" if body.backup_ref.strip() else "unknown",
    }
    stopped = "blocked" in checks.values() or any(c["status"] == "insufficient" for c in capacity.values())
    needs_review = "unknown" in checks.values() or any(c["status"] == "unknown" for c in capacity.values())
    outcome = ("blocked" if stopped else "needs_review" if needs_review else
               "simulated_rollback" if body.scenario != "normal" else "simulated_pass")
    inventory = []
    for asset in (src, dst):
        details = db.get(AssetDetails, asset.id)
        inventory.append({"id": asset.id, "name": asset.name, "source": asset.source, "region": asset.region,
                          "lifecycle": asset.lifecycle, "provider": details.provider if details else None})
    return dict(outcome=outcome, inventory=inventory, checks=checks, capacity=capacity, source_nodes=relations[src.id],
                target_nodes=relations[dst.id], affected_paths=[list(row[:3]) for row in sorted(paths) if row[3] == src.id],
                source_environment=source_env, target_environment=target_env,
                checkpoints=[{"key": "preflight", "state": outcome if stopped or needs_review else "passed"},
                             {"key": "target_validation", "state": "skipped" if stopped or needs_review else
                              "failed" if body.scenario == "target_fails" else "simulated"},
                             {"key": "cutover_validation", "state": "skipped" if stopped or needs_review or body.scenario == "target_fails" else
                              "failed" if body.scenario == "cutover_fails" else "simulated"}],
                rollback=["保留来源资产和原绑定", "核对原线路修订及恢复点", "复检来源服务、证书和线路后结束维护"])


def public(row):
    return dict(id=row.id, inputs=row.inputs, result=row.result, created_at=row.created_at, archived_at=row.archived_at)


@router.post("")
def create(body: Plan, user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    lock_inventory(db)
    inputs = body.model_dump(mode="json", exclude={"request_key"})
    row = db.scalar(select(MigrationDrill).where(MigrationDrill.user_id == user.id, MigrationDrill.request_key == body.request_key))
    if row:
        if row.inputs != inputs:
            raise HTTPException(409, "此提交编号已用于不同计划")
        return public(row)
    if body.source_id == body.target_id or body.closes_at <= max(body.opens_at, utcnow()):
        raise HTTPException(422, "资产或维护窗口无效")
    src, dst = (owned(db, user.id, asset_id) for asset_id in (body.source_id, body.target_id))
    row = MigrationDrill(user_id=user.id, request_key=body.request_key,
                         inputs=inputs, result=simulate(db, user.id, src, dst, body))
    db.add(row)
    commit(db)
    return public(row)


@router.get("")
def history(user: User = Depends(get_current_admin), db: Session = Depends(get_db), before: int | None = None):
    query = select(MigrationDrill).where(MigrationDrill.user_id == user.id)
    if before is not None:
        if not 0 < before < 2**63:
            raise HTTPException(422, "无效的分页编号")
        query = query.where(MigrationDrill.id < before)
    return [public(row) for row in db.scalars(query.order_by(MigrationDrill.id.desc()).limit(50))]


@router.post("/{drill_id}/archive")
def archive(drill_id: int, user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    lock_inventory(db)
    row = db.get(MigrationDrill, drill_id)
    if not row or row.user_id != user.id:
        raise HTTPException(404, "演练不存在")
    if row.archived_at is None:
        row.archived_at = utcnow()
        commit(db)
    return public(row)
