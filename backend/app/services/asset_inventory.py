"""Phase 01 inventory backfill and ownership-scoped queries."""
from collections import Counter
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.asset_models import Asset, AssetBackfillProgress, Binding, Hop, Line, NodeRef, PanelRef, PathRevision
from app.models import InstanceSetting, User, utcnow

PANEL_KEY = "xiaov2board:legacy"


def legacy_conflicts(db: Session) -> list[tuple[int, str]]:
    settings = db.scalars(select(InstanceSetting).order_by(InstanceSetting.id)).all()
    owners = set(db.scalars(select(User.id)))
    node_counts = Counter((row.xiaov2board_node_type, row.xiaov2board_node_id)
                          for row in settings if row.xiaov2board_node_id is not None)
    external_names = Counter((row.user_id, row.region, row.instance_name)
                             for row in settings if row.credential_id is None)
    conflicts = []
    for row in settings:
        node_type, node_id = row.xiaov2board_node_type, row.xiaov2board_node_id
        if row.user_id not in owners:
            conflicts.append((row.id, "missing_owner"))
        if row.credential_id is None and external_names[row.user_id, row.region, row.instance_name] > 1:
            conflicts.append((row.id, "duplicate_external_name"))
        if node_id is None and node_type or node_id is not None and (not node_type or node_id <= 0):
            conflicts.append((row.id, "invalid_node_reference"))
        elif node_id is not None and node_counts[node_type, node_id] > 1:
            conflicts.append((row.id, "duplicate_node_binding"))
    return conflicts


def backfill(engine, batch_size: int = 100) -> list[tuple[int, str]]:
    """Run as a single offline importer. Each committed batch can be resumed."""
    if batch_size < 1:
        raise ValueError("batch_size must be positive")
    with Session(engine) as db:
        conflicts = legacy_conflicts(db)
    excluded = {setting_id for setting_id, reason in conflicts if reason != "duplicate_external_name"}
    while True:
        with Session(engine) as db, db.begin():
            progress = db.get(AssetBackfillProgress, 1)
            if progress is None:
                progress = AssetBackfillProgress(id=1, last_setting_id=0)
                db.add(progress)
            rows = db.scalars(select(InstanceSetting).where(InstanceSetting.id > progress.last_setting_id)
                              .order_by(InstanceSetting.id).limit(batch_size)).all()
            if not rows:
                progress.last_setting_id = 0
                return conflicts
            panel = db.scalar(select(PanelRef).where(PanelRef.key == PANEL_KEY))
            if panel is None:
                panel = PanelRef(key=PANEL_KEY)
                db.add(panel)
                db.flush()
            for row in rows:
                asset = db.scalar(select(Asset).where(Asset.setting_id == row.id, Asset.setting_created_at == row.created_at))
                if asset is None and (row.id, "missing_owner") not in conflicts:
                    asset = Asset(setting_id=row.id, setting_created_at=row.created_at, user_id=row.user_id,
                                  source="aws" if row.credential_id is not None else "external",
                                  name=row.instance_name, region=row.region)
                    db.add(asset)
                    db.flush()
                if asset is None or asset.user_id != row.user_id or row.id in excluded or row.xiaov2board_node_id is None:
                    continue
                node = db.scalar(select(NodeRef).where(
                    NodeRef.panel_id == panel.id, NodeRef.node_type == row.xiaov2board_node_type,
                    NodeRef.remote_id == row.xiaov2board_node_id))
                if node is None:
                    node = NodeRef(panel_id=panel.id, node_type=row.xiaov2board_node_type,
                                   remote_id=row.xiaov2board_node_id)
                    db.add(node)
                    db.flush()
                if db.scalar(select(Binding.id).where(Binding.node_id == node.id).limit(1)) is None:
                    db.add(Binding(asset_id=asset.id, node_id=node.id, source="legacy"))
            progress.last_setting_id = rows[-1].id


def read_assets(db: Session, user_id: int) -> list[dict]:
    """Return the saved inventory and the current legacy binding for comparison."""
    rows = db.execute(select(Asset, InstanceSetting).outerjoin(
        InstanceSetting, (InstanceSetting.id == Asset.setting_id) & (InstanceSetting.user_id == Asset.user_id)
        & (InstanceSetting.created_at == Asset.setting_created_at),
    ).where(Asset.user_id == user_id).order_by(Asset.id))
    bindings = {}
    for asset_id, source, node_type, remote_id in db.execute(
        select(Binding.asset_id, Binding.source, NodeRef.node_type, NodeRef.remote_id)
        .join(Asset, Asset.id == Binding.asset_id).join(NodeRef, NodeRef.id == Binding.node_id)
        .where(Asset.user_id == user_id, Binding.ended_at.is_(None)).order_by(Binding.id)
    ):
        bindings.setdefault(asset_id, []).append((source, node_type, remote_id))
    return [{
        "bindings": bindings.get(asset.id, []),
        "asset_id": asset.id, "source": asset.source, "name": setting.instance_name if setting else asset.name,
        "region": setting.region if setting else asset.region, "legacy_present": setting is not None,
        "legacy_node": (setting.xiaov2board_node_type, setting.xiaov2board_node_id)
        if setting and setting.xiaov2board_node_id is not None else None,
    } for asset, setting in rows]


def record_path(db: Session, user_id: int, line_id: int, path_key: str, asset_ids: Sequence[int]) -> PathRevision:
    """Append an ordered revision within the caller's transaction."""
    line = db.get(Line, line_id)
    if line is None or line.user_id != user_id or not path_key.strip():
        raise ValueError("invalid line or path")
    if len(asset_ids) < 2 or len(set(asset_ids)) != len(asset_ids):
        raise ValueError("a path requires distinct entry and exit assets")
    owned_ids = set(db.scalars(select(Asset.id).where(Asset.user_id == user_id, Asset.id.in_(asset_ids))))
    if owned_ids != set(asset_ids):
        raise ValueError("path assets must belong to the line owner")
    latest = db.scalar(select(PathRevision).where(
        PathRevision.line_id == line_id, PathRevision.path_key == path_key,
    ).order_by(PathRevision.revision.desc()).limit(1))
    now = utcnow()
    if latest is not None and latest.ended_at is None:
        latest.ended_at = now
        db.flush()
    path = PathRevision(line_id=line_id, path_key=path_key,
                        revision=latest.revision + 1 if latest else 1, started_at=now)
    db.add(path)
    db.flush()
    roles = ["entry", *(["relay"] * (len(asset_ids) - 2)), "exit"]
    db.add_all(Hop(path_revision_id=path.id, position=position, asset_id=asset_id, role=role)
               for position, (asset_id, role) in enumerate(zip(asset_ids, roles)))
    return path
