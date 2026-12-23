from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.asset_batch_models import AssetBatch, AssetRevision
from app.asset_models import Asset, AssetDetails, AssetRole, Hop, PathRevision
from app.database import get_db
from app.deps import get_current_admin
from app.models import User, utcnow
from app.routers.assets import DetailsInput, commit, lock_inventory

router = APIRouter(prefix="/asset-batches", tags=["asset-batches"])


class PreviewInput(BaseModel):
    asset_ids: list[int] = Field(min_length=1, max_length=1000)
    tags: list[str] | None = Field(None, max_length=20)
    group_name: str | None = Field(None, max_length=64)
    roles: list[Literal["entry", "relay", "exit"]] | None = Field(None, max_length=3)


def current(db, asset_id):
    details = db.get(AssetDetails, asset_id)
    revision = db.get(AssetRevision, asset_id)
    roles = sorted(db.scalars(select(AssetRole.role).where(AssetRole.asset_id == asset_id)))
    return {"tags": details.tags if details else [], "roles": roles,
            "group_name": revision.group_name if revision else ""}, revision.version if revision else 0


def blocked(db, asset_id, patch):
    if "roles" not in patch:
        return False
    assigned = set(db.scalars(select(Hop.role).join(PathRevision)
                              .where(Hop.asset_id == asset_id, PathRevision.ended_at.is_(None))))
    return not assigned.issubset(patch["roles"])


def own_batch(db, batch_id, user_id):
    batch = db.get(AssetBatch, batch_id)
    if batch is None or batch.user_id != user_id:
        raise HTTPException(404, "批次不存在")
    return batch


def public(batch):
    return dict(id=batch.id, created_at=batch.created_at, rows=batch.rows,
                applied_at=batch.applied_at, undone_at=batch.undone_at)


@router.get("/groups")
def groups(user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    return dict(db.execute(select(AssetRevision.asset_id, AssetRevision.group_name)
                           .join(Asset).where(Asset.user_id == user.id)).all())


@router.post("/preview")
def preview(body: PreviewInput, user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    patch = body.model_dump(exclude={"asset_ids"}, exclude_none=True)
    if not patch:
        raise HTTPException(422, "请选择需要修改的字段")
    if "tags" in patch:
        patch["tags"] = list(dict.fromkeys(tag.strip() for tag in patch["tags"] if tag.strip()))
        if any(len(tag) > 48 for tag in patch["tags"]):
            raise HTTPException(422, "标签最多 48 字")
    if "roles" in patch:
        patch["roles"] = sorted(set(patch["roles"]))
    if "group_name" in patch:
        patch["group_name"] = patch["group_name"].strip()
    ids = sorted(set(body.asset_ids))
    assets = {a.id: a for a in db.scalars(select(Asset).where(Asset.id.in_(ids), Asset.user_id == user.id))}
    if assets.keys() != set(ids):
        raise HTTPException(404, "有资产不存在或无权访问")
    rows = []
    for asset_id in ids:
        values, version = current(db, asset_id)
        before = {key: values[key] for key in patch}
        status = "role_in_use" if blocked(db, asset_id, patch) else "unchanged" if before == patch else "ready"
        rows.append(dict(asset_id=asset_id, name=assets[asset_id].name, version=version,
                         before=before, after=patch, status=status))
    batch = AssetBatch(user_id=user.id, rows=rows)
    db.add(batch)
    commit(db)
    return public(batch)


@router.get("")
def list_batches(user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    rows = db.scalars(select(AssetBatch).where(AssetBatch.user_id == user.id)
                      .order_by(AssetBatch.id.desc()).limit(50))
    return [dict(id=row.id, created_at=row.created_at, applied_at=row.applied_at,
                 undone_at=row.undone_at, targets=len(row.rows)) for row in rows]


@router.get("/{batch_id}")
def detail(batch_id: int, user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    return public(own_batch(db, batch_id, user.id))


def change(db, batch, undo):
    rows = []
    for original in batch.rows:
        row = dict(original)
        rows.append(row)
        if row["status"] != ("applied" if undo else "ready"):
            continue
        asset_id = row["asset_id"]
        asset = db.get(Asset, asset_id)
        patch = row["before" if undo else "after"]
        values, current_version = current(db, asset_id)
        expected = row["version"] + int(undo)
        expected_values = row["after" if undo else "before"]
        if not asset or asset.user_id != batch.user_id or current_version != expected or any(
            values[key] != value for key, value in expected_values.items()
        ):
            row["undo_status" if undo else "status"] = "conflict"
            continue
        if blocked(db, asset_id, patch):
            row["undo_status" if undo else "status"] = "role_in_use"
            continue
        revision = db.get(AssetRevision, asset_id)
        if revision is None:
            revision = AssetRevision(asset_id=asset_id, group_name="")
            db.add(revision)
        revision.version = expected + 1
        if "group_name" in patch:
            revision.group_name = patch["group_name"]
        if "tags" in patch:
            details = db.get(AssetDetails, asset_id)
            if details is None:
                defaults = DetailsInput().model_dump(exclude={"roles", "tags"})
                details = AssetDetails(asset_id=asset_id, **defaults)
                db.add(details)
            details.tags = patch["tags"]
        if "roles" in patch:
            db.execute(delete(AssetRole).where(AssetRole.asset_id == asset_id))
            db.add_all(AssetRole(asset_id=asset_id, role=role) for role in patch["roles"])
        row["undo_status" if undo else "status"] = "restored" if undo else "applied"
    batch.rows = rows


@router.post("/{batch_id}/{action}")
def execute(batch_id: int, action: Literal["apply", "undo"], user: User = Depends(get_current_admin),
            db: Session = Depends(get_db)):
    lock_inventory(db)
    batch = own_batch(db, batch_id, user.id)
    if action == "apply" and batch.applied_at is None:
        change(db, batch, False)
        batch.applied_at = utcnow()
        commit(db)
    elif action == "undo":
        if batch.applied_at is None:
            raise HTTPException(409, "批次尚未提交")
        if batch.undone_at is None:
            change(db, batch, True)
            batch.undone_at = utcnow()
            commit(db)
    return public(batch)
