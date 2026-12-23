"""Read-only panel inventory with an owner-scoped local snapshot."""
import hashlib
from datetime import timezone

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from app.asset_models import Asset, Binding, NodeRef, PanelRef
from app.database import get_db
from app.deps import get_current_admin
from app.models import InstanceSetting, ServerOpsProfile, User, utcnow
from app.panel_inventory_models import PanelInventorySnapshot
from app.services import health, xiaov2board

router = APIRouter(prefix="/panel-inventory", tags=["panel-inventory"])


def panel_identity(config):
    return hashlib.sha256((config.base_url + "\n" + config.admin_path).encode()).hexdigest()


def safe_text(value, limit):
    return value[:limit] if isinstance(value, str) else None


def safe_int(value):
    return value if type(value) is int and 0 <= value < 2**63 else None


def normalize(rows):
    nodes = {}
    for raw in rows:
        node_type, node_id = raw.get("type"), safe_int(raw.get("id"))
        if node_type not in xiaov2board.SUPPORTED_NODE_TYPES or not node_id:
            continue
        key = (node_type, node_id)
        if key in nodes:
            raise HTTPException(502, "面板返回重复节点，已保留上次快照")
        tags, groups = raw.get("tags"), raw.get("group_id")
        nodes[key] = dict(
            type=node_type, id=node_id, protocol=safe_text(raw.get("protocol"), 32) if node_type == "v2node" else node_type, name=safe_text(raw.get("name"), 128),
            parent_known=raw.get("parent_known", "parent_id" in raw) is True,
            parent_id=safe_int(raw.get("parent_id")),
            visible=str(raw.get("show")).lower() in ("1", "true")
                    if str(raw.get("show")).lower() in ("0", "1", "false", "true") else None,
            port=safe_int(raw.get("port")) if type(raw.get("port")) is int else safe_text(raw.get("port"), 32),
            server_port=safe_int(raw.get("server_port")) if type(raw.get("server_port")) is int else safe_text(raw.get("server_port"), 32),
            host=safe_text(raw.get("host"), 255),
            tags=[v[:64] for v in tags[:50] if isinstance(v, str)] if isinstance(tags, list) else None,
            groups=[int(v) for v in groups[:50] if safe_int(v) is not None
                    or isinstance(v, str) and len(v) <= 18 and v.isascii() and v.isdecimal()] if isinstance(groups, list) else None,
            last_check_at=safe_text(raw.get("last_check_at"), 64),
            available_status=safe_int(raw.get("available_status")), traffic_bytes=safe_int(raw.get("traffic_bytes")),
        )
    return list(nodes.values())


@router.post("/sync")
def sync(user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    started = utcnow()
    user_id = user.id
    db.rollback()
    try:
        config = xiaov2board.runtime_config()
        if not config.configured:
            raise HTTPException(409, "XiaoV2board 尚未配置")
        identity = panel_identity(config)
        nodes = normalize(xiaov2board.list_nodes(config=config))
        try:
            names = xiaov2board.list_group_names(config)
        except xiaov2board.Xiaov2boardError:
            names = None
        for node in nodes:
            node["group_names"] = None if names is None else {str(i): names[i] for i in node["groups"] or [] if i in names}
        if panel_identity(xiaov2board.runtime_config()) != identity:
            raise HTTPException(409, "面板配置已变更")
    except xiaov2board.Xiaov2boardError as exc:
        raise HTTPException(502, "读取面板失败，已保留上次快照") from exc
    stmt = insert(PanelInventorySnapshot).values(user_id=user_id, panel_key=identity,
                                                started_at=started, nodes=nodes)
    db.execute(stmt.on_conflict_do_update(index_elements=["user_id"], set_={
        "panel_key": identity, "started_at": started, "nodes": nodes,
    }, where=PanelInventorySnapshot.started_at <= started))
    db.commit()
    return {"received": len(nodes)}


@router.get("")
def inventory(response: Response, user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    snapshot = db.get(PanelInventorySnapshot, user.id)
    if not snapshot:
        return {"synced_at": None, "nodes": [], "unconfirmed": []}
    try:
        config = xiaov2board.runtime_config()
        if not config.configured or panel_identity(config) != snapshot.panel_key:
            return {"synced_at": None, "nodes": [], "unconfirmed": [], "panel_changed": True}
    except xiaov2board.Xiaov2boardError:
        return {"synced_at": None, "nodes": [], "unconfirmed": [], "panel_changed": True}
    legacy, candidates, saved = {}, {}, {}
    settings = db.scalars(select(InstanceSetting).where(InstanceSetting.user_id == user.id))
    for row in settings:
        if row.xiaov2board_node_id is not None and row.xiaov2board_node_type:
            key = (row.xiaov2board_node_type, row.xiaov2board_node_id)
            legacy.setdefault(key, []).append(row.id)
        candidates.setdefault(row.instance_name.strip().casefold(), []).append(row.id)
    for binding, asset, node in db.execute(select(Binding, Asset, NodeRef).select_from(Binding)
            .join(Asset, Asset.id == Binding.asset_id).join(NodeRef, NodeRef.id == Binding.node_id)
            .join(PanelRef, PanelRef.id == NodeRef.panel_id).where(
                Asset.user_id == user.id, Binding.ended_at.is_(None), PanelRef.key == "xiaov2board:legacy")):
        saved.setdefault((node.node_type, node.remote_id), []).append({
            "asset_id": asset.id, "setting_id": asset.setting_id, "name": asset.name,
        })
    profiles = {p.setting_id: p for p in db.scalars(select(ServerOpsProfile).join(InstanceSetting).where(
        InstanceSetting.user_id == user.id))}
    children = {}
    for node in snapshot.nodes:
        if node.get("parent_id"):
            children.setdefault((node["type"], node["parent_id"]), []).append(node["id"])
    seen = {(n["type"], n["id"]) for n in snapshot.nodes}
    nodes = []
    for node in snapshot.nodes:
        key = node["type"], node["id"]
        old, local = legacy.get(key, []), saved.get(key, [])
        checks = []
        for setting_id in sorted(set(old) | {asset["setting_id"] for asset in local}):
            profile = profiles.get(setting_id)
            values = health.observations(utcnow(), profile)
            checks.append(dict(setting_id=setting_id, checked_at=profile.checked_at if profile else None,
                               **{k: values[k]["state"] for k in ("ssh", "service", "certificate")}))
        nodes.append(dict(node, children=children.get(key, []), inspections=checks, legacy_settings=old, local_assets=local,
                          candidates=candidates.get((node["name"] or "").strip().casefold(), []),
                          conflict=len(old) > 1 or bool(old and local and set(old) != {a["setting_id"] for a in local})))
    return dict(synced_at=snapshot.started_at.replace(tzinfo=timezone.utc), nodes=nodes,
                unconfirmed=[dict(type=t, id=i, legacy_settings=legacy.get((t,i), []),
                                  local_assets=saved.get((t,i), [])) for t,i in sorted((legacy.keys() | saved.keys()) - seen)])
