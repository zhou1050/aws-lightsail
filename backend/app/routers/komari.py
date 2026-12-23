"""Owner-scoped Komari bindings and directional quality views."""
from datetime import timedelta, timezone
from ipaddress import ip_address
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.asset_models import Asset, Hop, Line, PathRevision
from app.database import get_db
from app.deps import get_current_admin
from app.config import get_settings
from app.komari_models import KomariBinding, KomariConnection, KomariEdge
from app.models import InstanceKnownIp, InstanceSetting, User, utcnow
from app.security import encrypt_secret
from app.services import komari

router = APIRouter(prefix="/komari", tags=["komari"])


class ConnectionInput(BaseModel):
    url: str = Field(max_length=512)
    api_key: SecretStr = Field(default=SecretStr(""), max_length=512)


@router.get("/connection")
def connection(user: User = Depends(get_current_admin)):
    try:
        url, key = komari.credentials()
        return {"url": url, "has_key": bool(key)}
    except komari.KomariError:
        return {"url": get_settings().komari_url, "has_key": False}


@router.put("/connection")
@router.post("/connection/test")
def check_connection(body: ConnectionInput, request: Request,
                     user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    key = body.api_key.get_secret_value().strip()
    try:
        url = komari.validate_site(body.url, key)
    except komari.KomariError as exc:
        raise HTTPException(422, "请填写有效的公网 HTTPS 站点地址") from exc
    try:
        if not key:
            old_url, old_key = komari.credentials()
            if url != old_url.strip().rstrip("/"):
                raise HTTPException(422, "更换站点时请重新填写 API Key")
            key = old_key
        if key:
            # Public node lists alone cannot confirm that the supplied key works.
            komari.as_list(komari.read(url, key, "/api/admin/ping/"))
        nodes = komari.as_list(komari.read(url, key, "/api/nodes"))
        if nodes and not any(isinstance(node, dict) and isinstance(node.get("uuid"), str) for node in nodes):
            raise komari.KomariError("invalid_nodes")
    except (komari.KomariError, ValueError) as exc:
        if str(exc) == "non_public_address":
            raise HTTPException(422, "Komari 地址必须解析到公网 IP") from exc
        if str(exc) == "redirect_blocked":
            raise HTTPException(422, "Komari 返回跳转，请填写最终站点地址") from exc
        raise HTTPException(502, "Komari 连接失败，请核对地址和 API Key") from exc
    if request.method == "PUT":
        db.merge(KomariConnection(id=1, url=url, key_encrypted=encrypt_secret(key)))
        db.commit()
        komari.task_list.cache_clear()
        komari.history.cache_clear()
    return {"count": len(nodes)}


class BindingInput(BaseModel):
    node_uuid: UUID


class EdgeInput(BaseModel):
    source_id: int = Field(gt=0)
    target_id: int = Field(gt=0)
    task_id: int = Field(gt=0)
    confirmed_history: bool = False


def owned_asset(db, user_id, asset_id):
    asset = db.get(Asset, asset_id)
    if asset is None or asset.user_id != user_id:
        raise HTTPException(404, "资产不存在")
    return asset


def configured_site():
    try:
        return komari.site()
    except komari.KomariError as exc:
        raise HTTPException(409, "Komari 连接尚未配置或地址无效") from exc


def utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def host(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        return str(ip_address(value.strip("[]")))
    except ValueError:
        try:
            parsed = urlsplit(value if "://" in value else "//" + value)
            return parsed.hostname.rstrip(".").lower() if parsed.hostname and parsed.username is None else None
        except ValueError:
            return None


def target_address(db, asset):
    setting = db.scalar(select(InstanceSetting).where(
        InstanceSetting.id == asset.setting_id, InstanceSetting.created_at == asset.setting_created_at,
        InstanceSetting.user_id == asset.user_id))
    if not setting:
        return None
    if setting.credential_id is None:
        return host(setting.external_host)
    known = db.scalar(select(InstanceKnownIp).where(
        InstanceKnownIp.user_id == asset.user_id, InstanceKnownIp.credential_id == setting.credential_id,
        InstanceKnownIp.region == setting.region, InstanceKnownIp.instance_name == setting.instance_name))
    return host(known.public_ip) if known else None


def binding_rows(db, user_id, site):
    return db.scalars(select(KomariBinding).join(Asset).where(
        Asset.user_id == user_id, KomariBinding.site == site)).all()


def visible_nodes():
    nodes = {}
    for item in komari.as_list(komari.get("/api/nodes")):
        item = komari.as_object(item)
        try:
            node_uuid = str(UUID(item.get("uuid")))
        except (TypeError, ValueError, AttributeError):
            continue
        name = item.get("name")
        if isinstance(name, str):
            nodes[node_uuid] = name[:128]
    return nodes


@router.get("/bindings")
def bindings(user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    base = configured_site()
    result = {}
    now = utcnow()
    for row in binding_rows(db, user.id, base):
        at = komari.timestamp((row.metrics or {}).get("sample_at"))
        state = ("stale" if row.error or now - at > timedelta(minutes=3) else "recent") if at else "unknown"
        result[row.asset_id] = dict(node_uuid=row.node_uuid, metrics=row.metrics, status=state, error=row.error)
    return result


@router.get("/discovery")
def discovery(user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    base = configured_site()
    try:
        raw = komari.as_object(komari.get("/api/version"))
        nodes = visible_nodes()
        tasks, task_error = [], None
        try:
            tasks = [dict(id=t.get("id"), name=str(t.get("name", ""))[:128],
                          method=t.get("type"), target=str(t.get("target", ""))[:255],
                          interval=t.get("interval")) for t in komari.task_list(base, int(utcnow().timestamp() // 60))
                     if isinstance(t, dict) and type(t.get("id")) is int]
        except komari.KomariError as exc:
            task_error = str(exc)
    except komari.KomariError as exc:
        raise HTTPException(502, str(exc)) from exc
    by_name = {}
    for node_uuid, name in nodes.items():
        by_name.setdefault(name.strip().casefold(), []).append(node_uuid)
    return dict(version=str(raw.get("version", ""))[:50], nodes=[{"uuid": k, "name": v} for k, v in nodes.items()],
                tasks=tasks, task_error=task_error, candidates={
                    asset.id: by_name.get(asset.name.strip().casefold(), [])
                    for asset in db.scalars(select(Asset).where(Asset.user_id == user.id))
                })


@router.get("/nodes/{node_uuid}/latest")
def latest_node(node_uuid: UUID, response: Response, user: User = Depends(get_current_admin)):
    response.headers["Cache-Control"] = "no-store"
    configured_site()
    try:
        node = str(node_uuid)
        if node not in visible_nodes():
            raise HTTPException(404, "Komari 节点不可见")
        now = utcnow()
        metrics = komari.normalize_report(komari.get("/api/recent/" + node), node, now)
    except komari.KomariError as exc:
        raise HTTPException(502, "无法读取该节点的最新指标") from exc
    at = komari.timestamp((metrics or {}).get("sample_at"))
    return {"metrics": metrics, "status": "unknown" if not at else
            "stale" if now - at > timedelta(minutes=3) else "recent"}


@router.put("/bindings/{asset_id}")
def bind(asset_id: int, body: BindingInput, user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    owned_asset(db, user.id, asset_id)
    base, node = configured_site(), str(body.node_uuid)
    try:
        if node not in visible_nodes():
            raise HTTPException(422, "节点不可见")
    except komari.KomariError as exc:
        raise HTTPException(502, str(exc)) from exc
    row = db.get(KomariBinding, asset_id)
    if row is None or (row.site, row.node_uuid) != (base, node):
        db.merge(KomariBinding(asset_id=asset_id, site=base, node_uuid=node, metrics=None, error=None))
        try:
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            raise HTTPException(409, "该节点已关联其他资产") from exc
    return {"asset_id": asset_id}


def refresh_asset(db, user, asset_id):
    owned_asset(db, user.id, asset_id)
    base = komari.site()
    binding = db.get(KomariBinding, asset_id)
    if not binding or binding.site != base:
        return "failed", "komari_unbound", None, False
    node = binding.node_uuid
    # Release the read transaction before waiting on the upstream gateway.
    db.rollback()
    try:
        metrics = komari.normalize_report(komari.get("/api/recent/" + node), node, utcnow())
        error = None if metrics else "no_recent_report"
    except komari.KomariError as exc:
        metrics, error = None, str(exc)
    current = db.get(KomariBinding, asset_id, populate_existing=True)
    if not current or (current.site, current.node_uuid) != (base, node):
        return "failed", "komari_binding_changed", None, False
    current.error = error
    if metrics and (not current.metrics or metrics["sample_at"] >= current.metrics.get("sample_at", "")):
        current.metrics = metrics
    db.commit()
    if error:
        return "failed", "komari_" + error, None, error == "upstream_unavailable"
    return "succeeded", None, {"metrics_received": True}, False


def path_pairs(db, user_id, path_id):
    path = db.scalar(select(PathRevision).join(Line).where(PathRevision.id == path_id, Line.user_id == user_id))
    if path is None:
        raise HTTPException(404, "路径不存在")
    ids = list(db.scalars(select(Hop.asset_id).where(Hop.path_revision_id == path_id).order_by(Hop.position)))
    direct = set(zip(ids, ids[1:]))
    ends = {(ids[0], ids[-1])} if len(ids) > 2 else set()
    return path, direct | ends | {(b, a) for a, b in direct | ends}


def task_metadata(base, task_id, node):
    tasks = komari.task_list(base, int(utcnow().timestamp() // 60))
    return next((row for row in tasks if isinstance(row, dict) and row.get("id") == task_id
                 and isinstance(row.get("clients"), list) and node in row["clients"]), None)


@router.put("/paths/{path_id}/edge")
def configure_edge(path_id: int, body: EdgeInput, user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    path, pairs = path_pairs(db, user.id, path_id)
    if path.ended_at:
        raise HTTPException(409, "历史路径无法修改探测映射")
    if (body.source_id, body.target_id) not in pairs:
        raise HTTPException(422, "设备对不属于该路径")
    owned_asset(db, user.id, body.source_id)
    target = owned_asset(db, user.id, body.target_id)
    base = configured_site()
    binding = db.get(KomariBinding, body.source_id)
    if not binding or binding.site != base:
        raise HTTPException(422, "源设备尚未关联 Komari")
    address = target_address(db, target)
    try:
        task = task_metadata(base, body.task_id, binding.node_uuid)
    except komari.KomariError as exc:
        raise HTTPException(502, str(exc)) from exc
    if not address or not task or host(task.get("target")) != address:
        raise HTTPException(422, "探测任务的源节点或目标地址与设备对不匹配")
    method, interval = task.get("type"), task.get("interval")
    if method not in ("icmp", "tcp", "http", "https") or type(interval) is not int or not 1 <= interval <= 86400:
        raise HTTPException(422, "任务探测方式或间隔不受支持")
    key = (body.source_id, body.target_id)
    existing = db.get(KomariEdge, key)
    identity = (base, binding.node_uuid, body.task_id, task["target"], method, interval)
    if existing and (existing.site, existing.source_uuid, existing.task_id, existing.destination,
                     existing.method, existing.interval) == identity and not body.confirmed_history:
        return {"task_id": body.task_id}
    since = utcnow() - (komari.WINDOW if body.confirmed_history else timedelta())
    db.merge(KomariEdge(source_id=key[0], target_id=key[1], site=base, source_uuid=binding.node_uuid,
                        task_id=body.task_id, destination=task["target"], method=method, interval=interval, since=since))
    db.commit()
    return {"task_id": body.task_id}


@router.get("/paths/{path_id}/edge")
def quality(path_id: int, source_id: int, target_id: int, user: User = Depends(get_current_admin),
            db: Session = Depends(get_db)):
    path, pairs = path_pairs(db, user.id, path_id)
    if (source_id, target_id) not in pairs:
        raise HTTPException(404, "路径设备对不存在")
    owned_asset(db, user.id, source_id)
    target = owned_asset(db, user.id, target_id)
    edge = db.get(KomariEdge, (source_id, target_id))
    binding = db.get(KomariBinding, source_id)
    if not edge or not binding:
        return {"status": "uncovered", "reason": "unmapped"}
    try:
        base = komari.site()
        if (base, binding.node_uuid) != (edge.site, edge.source_uuid) or host(edge.destination) != target_address(db, target):
            return {"status": "uncovered", "reason": "mapping_changed"}
        now = utcnow()
        task = task_metadata(base, edge.task_id, edge.source_uuid)
        if not task or (task.get("target"), task.get("type"), task.get("interval")) != (edge.destination, edge.method, edge.interval):
            return {"status": "uncovered", "reason": "mapping_changed"}
        data = komari.history(base, edge.source_uuid, edge.task_id, int(now.timestamp() // 60))
        end = min(now, utc(path.ended_at)) if path.ended_at else now
        points = komari.ping_points(data.get("records"), edge.source_uuid, edge.task_id, end - komari.WINDOW, end)
        summary = komari.summarize(points, end, max(utc(edge.since), utc(path.started_at)), edge.interval)
    except komari.KomariError as exc:
        return {"status": "uncovered", "reason": str(exc)}
    return dict(status="sampled" if summary["covered_buckets"] else "uncovered",
                reason=None if summary["covered_buckets"] else "no_samples",
                task_id=edge.task_id, method=edge.method, interval=edge.interval,
                start=(end - komari.WINDOW).isoformat(), end=end.isoformat(), **summary)
