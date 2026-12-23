"""Owner-scoped asset inventory and local route editing."""
from datetime import date
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.asset_batch_models import AssetRevision
from app.asset_models import Asset, AssetAddressHistory, AssetDetails, CtyunAssetRef, AssetRole, Hop, Line, PathRevision
from app.ctyun_import import Record, reconcile
from app.database import get_db
from app.deps import get_current_admin
from app.models import InstanceKnownIp, InstanceLoginCheck, InstanceSetting, ServerOpsProfile, User, utcnow
from app.services.asset_inventory import read_assets, record_path

router = APIRouter(prefix="/assets", tags=["assets"])


class CtyunImportInput(BaseModel):
    records: list[Record] = Field(min_length=1, max_length=500)
    apply: bool = False


@router.post("/ctyun/import")
def import_ctyun(body: CtyunImportInput, user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    if body.apply:
        lock_inventory(db)
    try:
        result = reconcile(db, user.id, body.records, body.apply)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if body.apply:
        commit(db)
    return result


class DetailsInput(BaseModel):
    provider: str = Field("", max_length=64)
    country: str = Field("", max_length=64)
    expires_on: date | None = None
    monthly_cost: Decimal | None = Field(None, ge=0, max_digits=12, decimal_places=2)
    currency: str = Field("", pattern=r"^([A-Z]{3})?$")
    reset_day: int | None = Field(None, ge=1, le=31)
    allowance_gb: float | None = Field(None, ge=0, allow_inf_nan=False)
    tags: list[str] = Field(default_factory=list, max_length=20)
    roles: list[Literal["entry", "relay", "exit"]] = Field(default_factory=list, max_length=3)


class PathInput(BaseModel):
    line_name: str = Field(min_length=1, max_length=100)
    path_key: str = Field(min_length=1, max_length=100)
    asset_ids: list[int] = Field(min_length=2, max_length=64)
    expected_revision: int = Field(ge=0)


def lock_inventory(db: Session):
    # Serialize validation with writes to prevent path creation and role removal racing.
    if db.get_bind().dialect.name == "sqlite":
        try:
            db.execute(text("BEGIN IMMEDIATE"))
        except OperationalError as exc:
            db.rollback()
            raise HTTPException(409, "资产数据库繁忙，请稍后重试") from exc


def commit(db: Session):
    try:
        db.commit()
    except (IntegrityError, OperationalError) as exc:
        db.rollback()
        raise HTTPException(409, "资产数据已变化或暂时繁忙，请刷新后重试") from exc


@router.get("")
def inventory(user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    indexed = {row["asset_id"]: row for row in read_assets(db, user.id)}
    rows = db.execute(
        select(Asset, InstanceSetting, AssetDetails, ServerOpsProfile, InstanceKnownIp, InstanceLoginCheck)
        .outerjoin(InstanceSetting, (InstanceSetting.id == Asset.setting_id)
                   & (InstanceSetting.created_at == Asset.setting_created_at)
                   & (InstanceSetting.user_id == Asset.user_id))
        .outerjoin(AssetDetails, AssetDetails.asset_id == Asset.id)
        .outerjoin(ServerOpsProfile, ServerOpsProfile.setting_id == InstanceSetting.id)
        .outerjoin(InstanceKnownIp, (InstanceKnownIp.user_id == Asset.user_id)
                   & (InstanceKnownIp.credential_id == InstanceSetting.credential_id)
                   & (InstanceKnownIp.region == InstanceSetting.region)
                   & (InstanceKnownIp.instance_name == InstanceSetting.instance_name))
        .outerjoin(InstanceLoginCheck, (InstanceLoginCheck.user_id == Asset.user_id)
                   & (InstanceLoginCheck.credential_id == InstanceSetting.credential_id)
                   & (InstanceLoginCheck.region == InstanceSetting.region)
                   & (InstanceLoginCheck.instance_name == InstanceSetting.instance_name))
        .where(Asset.user_id == user.id).order_by(Asset.id)
    )
    roles = {}
    for asset_id, role in db.execute(select(AssetRole.asset_id, AssetRole.role)
                                     .join(Asset).where(Asset.user_id == user.id)):
        roles.setdefault(asset_id, []).append(role)
    history = {}
    ranked = (select(AssetAddressHistory.asset_id, AssetAddressHistory.address, AssetAddressHistory.observed_at,
                     func.row_number().over(partition_by=AssetAddressHistory.asset_id,
                                            order_by=(AssetAddressHistory.observed_at.desc(),
                                                      AssetAddressHistory.id.desc())).label("rank"))
              .join(Asset).where(Asset.user_id == user.id).subquery())
    for asset_id, address, observed_at in db.execute(
        select(ranked.c.asset_id, ranked.c.address, ranked.c.observed_at)
        .where(ranked.c.rank <= 10).order_by(ranked.c.rank)
    ):
        history.setdefault(asset_id, []).append({"address": address, "observed_at": observed_at})
    ctyun = {row.asset_id: row for row in db.scalars(
        select(CtyunAssetRef).where(CtyunAssetRef.user_id == user.id))}
    assets = []
    for asset, setting, details, profile, ip, login in rows:
        cloud = ctyun.get(asset.id)
        assets.append(dict(indexed[asset.id], ctyun=dict(instance_id=cloud.instance_id,
                           status=cloud.cloud_status, flavor=cloud.flavor) if cloud else None, setting_id=asset.setting_id if setting else None,
                           credential_id=setting.credential_id if setting else None,
                           address=setting.external_host if setting else None,
                           last_ip=ip.public_ip if ip else None, last_ip_at=ip.seen_at if ip else None,
                           address_history=history.get(asset.id, []),
                           ssh_status=login.status if login and ip and login.checked_ip == ip.public_ip else None,
                           ssh_enrolled=profile is not None, checked_at=profile.checked_at if profile else None,
                           details=DetailsInput.model_validate(details, from_attributes=True).model_dump()
                           if details else DetailsInput().model_dump(),
                           roles=roles.get(asset.id, [])))
    paths = {}
    for line, revision, hop in db.execute(select(Line, PathRevision, Hop).select_from(Line)
                                         .join(PathRevision, PathRevision.line_id == Line.id)
                                         .join(Hop, Hop.path_revision_id == PathRevision.id)
                                         .where(Line.user_id == user.id)
                                         .order_by(Line.id, PathRevision.path_key, PathRevision.revision.desc(), Hop.position)):
        path = paths.setdefault(revision.id, dict(id=revision.id, line_name=line.name, path_key=revision.path_key,
                                revision=revision.revision, active=revision.ended_at is None,
                                started_at=revision.started_at, ended_at=revision.ended_at, asset_ids=[]))
        path["asset_ids"].append(hop.asset_id)
    return {"assets": assets, "paths": list(paths.values())}


@router.post("/sync")
def sync(user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    lock_inventory(db)
    existing = {(asset.setting_id, asset.setting_created_at): asset for asset in
                db.scalars(select(Asset).where(Asset.user_id == user.id))}
    last = {}
    for item in db.scalars(select(AssetAddressHistory).join(Asset).where(Asset.user_id == user.id)
                           .order_by(AssetAddressHistory.id)):
        last[item.asset_id] = item
    known = {(item.credential_id, item.region, item.instance_name): item for item in
             db.scalars(select(InstanceKnownIp).where(InstanceKnownIp.user_id == user.id))}
    added = 0
    try:
        for row in db.scalars(select(InstanceSetting).where(InstanceSetting.user_id == user.id)):
            asset = existing.get((row.id, row.created_at))
            if asset is None:
                asset = Asset(user_id=user.id, setting_id=row.id, setting_created_at=row.created_at,
                              source="aws" if row.credential_id is not None else "external",
                              name=row.instance_name, region=row.region)
                db.add(asset)
                db.flush()
                added += 1
            ip = known.get((row.credential_id, row.region, row.instance_name))
            address = row.external_host if asset.source == "external" else ip.public_ip if ip else None
            previous = last.get(asset.id)
            if address and (not previous or previous.address != address):
                db.add(AssetAddressHistory(asset_id=asset.id, source=asset.source, address=address,
                                           observed_at=ip.seen_at if ip else utcnow()))
        commit(db)
    except (IntegrityError, OperationalError) as exc:
        db.rollback()
        raise HTTPException(409, "资产同步冲突，请刷新后重试") from exc
    return {"added": added}


@router.put("/{asset_id}/details")
def update_details(asset_id: int, body: DetailsInput, user: User = Depends(get_current_admin),
                   db: Session = Depends(get_db)):
    lock_inventory(db)
    asset = db.get(Asset, asset_id)
    if asset is None or asset.user_id != user.id:
        raise HTTPException(404, "资产不存在")
    tags = list(dict.fromkeys(tag.strip() for tag in body.tags if tag.strip()))
    if any(len(tag) > 48 for tag in tags) or body.monthly_cost is not None and not body.currency:
        raise HTTPException(422, "标签最多 48 字，费用需要币种")
    assigned = set(db.scalars(select(Hop.role).join(PathRevision)
                              .where(Hop.asset_id == asset_id, PathRevision.ended_at.is_(None))))
    if not assigned.issubset(body.roles):
        raise HTTPException(409, "角色仍被有效线路引用")
    data = body.model_dump(exclude={"roles", "tags"})
    details = db.get(AssetDetails, asset_id)
    if details is None:
        details = AssetDetails(asset_id=asset_id)
        db.add(details)
    for key, value in dict(data, tags=tags).items():
        setattr(details, key, value)
    db.execute(delete(AssetRole).where(AssetRole.asset_id == asset_id))
    db.add_all(AssetRole(asset_id=asset_id, role=role) for role in set(body.roles))
    revision = db.get(AssetRevision, asset_id)
    if revision is None:
        db.add(AssetRevision(asset_id=asset_id, version=1))
    else:
        revision.version += 1
    commit(db)
    return {"asset_id": asset_id}


@router.post("/paths")
def save_path(body: PathInput, user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    lock_inventory(db)
    name, key = body.line_name.strip(), body.path_key.strip()
    if not name or not key:
        raise HTTPException(422, "请输入线路与路径名称")
    line = db.scalar(select(Line).where(Line.user_id == user.id, Line.name == name))
    try:
        if line is None:
            line = Line(user_id=user.id, name=name)
            db.add(line)
            db.flush()
        latest = db.scalar(select(PathRevision.revision).where(PathRevision.line_id == line.id,
                           PathRevision.path_key == key).order_by(PathRevision.revision.desc()).limit(1))
        if (latest or 0) != body.expected_revision:
            raise HTTPException(409, "路径有更新，请刷新后重试")
        available_roles = set(db.execute(
            select(AssetRole.asset_id, AssetRole.role).join(Asset)
            .join(InstanceSetting, (InstanceSetting.id == Asset.setting_id)
                  & (InstanceSetting.created_at == Asset.setting_created_at)
                  & (InstanceSetting.user_id == Asset.user_id))
            .where(Asset.user_id == user.id, AssetRole.asset_id.in_(body.asset_ids))
        ).tuples())
        required = ["entry", *(["relay"] * (len(body.asset_ids) - 2)), "exit"]
        if any(pair not in available_roles for pair in zip(body.asset_ids, required)):
            raise ValueError("设备须具备对应角色")
        revision = record_path(db, user.id, line.id, key, body.asset_ids)
        version = revision.revision
        commit(db)
        return {"revision": version}
    except ValueError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    except (IntegrityError, OperationalError) as exc:
        db.rollback()
        raise HTTPException(409, "路径已变化或数据库繁忙，请刷新后重试") from exc
