from __future__ import annotations

import ipaddress
import re

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_admin
from app.models import EntryPoint, InstanceSetting, OperationLog, User
from app.schemas import ExternalNodeCreate, ExternalNodeOut, ExternalNodeUpdate
from app.services import xiaov2board

router = APIRouter(prefix="/external-nodes", tags=["external-nodes"])

_DOMAIN_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


def _normalize_host(value: str) -> str:
    host = value.strip().rstrip(".")
    if not host or "://" in host or any(char in host for char in "/?#@"):
        raise HTTPException(status_code=400, detail="探测地址只能填写 IP 或域名，不要带协议、端口或路径")
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        pass
    try:
        domain = host.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise HTTPException(status_code=400, detail="探测地址格式无效") from exc
    labels = domain.split(".")
    if len(domain) > 253 or len(labels) < 2 or any(
        not _DOMAIN_LABEL.fullmatch(label) for label in labels
    ):
        raise HTTPException(status_code=400, detail="探测地址格式无效")
    return domain


def _owned_external(db: Session, user_id: int, external_id: int) -> InstanceSetting:
    setting = (
        db.query(InstanceSetting)
        .filter(
            InstanceSetting.id == external_id,
            InstanceSetting.user_id == user_id,
            InstanceSetting.credential_id.is_(None),
        )
        .first()
    )
    if setting is None:
        raise HTTPException(status_code=404, detail="外部节点不存在")
    return setting


def _duplicate_name(
    db: Session,
    user_id: int,
    region: str,
    name: str,
    current_id: int | None = None,
) -> InstanceSetting | None:
    query = db.query(InstanceSetting).filter(
        InstanceSetting.user_id == user_id,
        InstanceSetting.credential_id.is_(None),
        InstanceSetting.region == region,
        InstanceSetting.instance_name == name,
    )
    if current_id is not None:
        query = query.filter(InstanceSetting.id != current_id)
    return query.first()


def _validate_panel_binding(
    db: Session,
    user_id: int,
    node_type: str | None,
    node_id: int | None,
    current_id: int | None,
    takeover: bool,
) -> InstanceSetting | None:
    if bool(node_type) != bool(node_id):
        raise HTTPException(status_code=400, detail="面板节点类型和节点 ID 必须同时设置")
    if not node_type or not node_id:
        return None
    query = db.query(InstanceSetting).filter(
        InstanceSetting.user_id == user_id,
        InstanceSetting.xiaov2board_node_type == node_type,
        InstanceSetting.xiaov2board_node_id == node_id,
    )
    if current_id is not None:
        query = query.filter(InstanceSetting.id != current_id)
    bound = query.first()
    if bound is not None and not takeover:
        raise HTTPException(
            status_code=409,
            detail=f"该面板节点已绑定 {bound.region}/{bound.instance_name}，确认接管后才能继续",
        )
    return bound


def _validate_entry(db: Session, user_id: int, entry_id: int | None) -> None:
    if entry_id is None:
        return
    exists = (
        db.query(EntryPoint)
        .filter(EntryPoint.id == entry_id, EntryPoint.user_id == user_id)
        .first()
    )
    if exists is None:
        raise HTTPException(status_code=404, detail="入口不存在")


def _confirm_panel_node(node_type: str | None, node_id: int | None) -> None:
    if not node_type or not node_id:
        return
    try:
        nodes = xiaov2board.list_nodes()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"读取面板节点失败: {exc}") from exc
    if not any(
        node.get("type") == node_type and int(node.get("id") or 0) == int(node_id)
        for node in nodes
    ):
        raise HTTPException(status_code=400, detail=f"面板节点 {node_type}#{node_id} 不存在")


def _to_out(setting: InstanceSetting) -> ExternalNodeOut:
    return ExternalNodeOut(
        id=setting.id,
        name=setting.instance_name,
        region=setting.region,
        external_host=setting.external_host or "",
        note=setting.note,
        monitor_enabled=bool(setting.monitor_enabled),
        monitor_port=int(setting.monitor_port or 443),
        monitor_failure_threshold=int(setting.monitor_failure_threshold or 3),
        monitor_status=setting.monitor_status or "disabled",
        monitor_failures=int(setting.monitor_failures or 0),
        monitor_last_checked_at=setting.monitor_last_checked_at,
        monitor_message=setting.monitor_message,
        xiaov2board_node_id=setting.xiaov2board_node_id,
        xiaov2board_node_type=setting.xiaov2board_node_type,
        active_entry_id=setting.active_entry_id,
        auto_change_ip=False,
        traffic_applicable=False,
        created_at=setting.created_at,
    )


@router.get("", response_model=list[ExternalNodeOut])
def list_external_nodes(
    user: User = Depends(get_current_admin), db: Session = Depends(get_db)
) -> list[ExternalNodeOut]:
    rows = (
        db.query(InstanceSetting)
        .filter(
            InstanceSetting.user_id == user.id,
            InstanceSetting.credential_id.is_(None),
        )
        .order_by(InstanceSetting.region.asc(), InstanceSetting.instance_name.asc())
        .all()
    )
    return [_to_out(row) for row in rows]


@router.post("", response_model=ExternalNodeOut, status_code=status.HTTP_201_CREATED)
def create_external_node(
    body: ExternalNodeCreate,
    user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> ExternalNodeOut:
    if body.auto_change_ip:
        raise HTTPException(status_code=400, detail="外部节点不支持 AWS 自动换 IP")
    if _duplicate_name(db, user.id, body.region, body.name) is not None:
        raise HTTPException(status_code=409, detail="该归属标签下已存在同名外部节点")
    _validate_entry(db, user.id, body.active_entry_id)
    bound = _validate_panel_binding(
        db,
        user.id,
        body.xiaov2board_node_type,
        body.xiaov2board_node_id,
        None,
        body.takeover_bound_node,
    )
    _confirm_panel_node(body.xiaov2board_node_type, body.xiaov2board_node_id)
    setting = InstanceSetting(
        user_id=user.id,
        credential_id=None,
        region=body.region,
        instance_name=body.name,
        external_host=_normalize_host(body.external_host),
        note=body.note,
        monitor_enabled=body.monitor_enabled,
        monitor_port=body.monitor_port,
        monitor_failure_threshold=body.monitor_failure_threshold,
        auto_change_ip=False,
        monitor_status="unknown" if body.monitor_enabled else "disabled",
        xiaov2board_node_id=body.xiaov2board_node_id,
        xiaov2board_node_type=body.xiaov2board_node_type,
        active_entry_id=body.active_entry_id,
    )
    if bound is not None:
        bound.xiaov2board_node_id = None
        bound.xiaov2board_node_type = None
        db.add(bound)
    db.add(setting)
    db.flush()
    db.add(
        OperationLog(
            user_id=user.id,
            action="create_external_node",
            region=setting.region,
            target=setting.instance_name,
            status="success",
            message=f"外部探测地址 {setting.external_host}:{setting.monitor_port}",
        )
    )
    db.commit()
    db.refresh(setting)
    return _to_out(setting)


@router.patch("/{external_id}", response_model=ExternalNodeOut)
def update_external_node(
    external_id: int,
    body: ExternalNodeUpdate,
    user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> ExternalNodeOut:
    setting = _owned_external(db, user.id, external_id)
    if body.auto_change_ip is True:
        raise HTTPException(status_code=400, detail="外部节点不支持 AWS 自动换 IP")
    fields = body.model_fields_set
    region = body.region if "region" in fields else setting.region
    name = body.name if "name" in fields else setting.instance_name
    if _duplicate_name(db, user.id, region, name, setting.id) is not None:
        raise HTTPException(status_code=409, detail="该归属标签下已存在同名外部节点")
    requested_type = (
        body.xiaov2board_node_type
        if "xiaov2board_node_type" in fields
        else setting.xiaov2board_node_type
    )
    requested_id = (
        body.xiaov2board_node_id
        if "xiaov2board_node_id" in fields
        else setting.xiaov2board_node_id
    )
    bound = _validate_panel_binding(
        db,
        user.id,
        requested_type,
        requested_id,
        setting.id,
        body.takeover_bound_node,
    )
    if {"xiaov2board_node_id", "xiaov2board_node_type"}.intersection(fields):
        _confirm_panel_node(requested_type, requested_id)
    requested_entry = body.active_entry_id if "active_entry_id" in fields else setting.active_entry_id
    _validate_entry(db, user.id, requested_entry)
    if bound is not None:
        bound.xiaov2board_node_id = None
        bound.xiaov2board_node_type = None
        db.add(bound)
    if "name" in fields:
        setting.instance_name = name
    if "region" in fields:
        setting.region = region
    if "external_host" in fields and body.external_host is not None:
        setting.external_host = _normalize_host(body.external_host)
    for field in ("note", "monitor_enabled", "monitor_port", "monitor_failure_threshold"):
        if field in fields:
            setattr(setting, field, getattr(body, field))
    if "xiaov2board_node_id" in fields or "xiaov2board_node_type" in fields:
        setting.xiaov2board_node_id = requested_id
        setting.xiaov2board_node_type = requested_type
    if "active_entry_id" in fields:
        setting.active_entry_id = requested_entry
    setting.auto_change_ip = False
    if not setting.monitor_enabled:
        setting.monitor_status = "disabled"
        setting.monitor_failures = 0
        setting.monitor_message = None
    elif "monitor_enabled" in fields:
        setting.monitor_status = "unknown"
    db.add(setting)
    db.commit()
    db.refresh(setting)
    return _to_out(setting)


@router.delete("/{external_id}")
def delete_external_node(
    external_id: int,
    user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> dict:
    setting = _owned_external(db, user.id, external_id)
    region = setting.region
    name = setting.instance_name
    db.delete(setting)
    db.add(
        OperationLog(
            user_id=user.id,
            action="delete_external_node",
            region=region,
            target=name,
            status="success",
            message="仅删除 NodeKeeper 外部节点记录，未操作面板节点或云资源",
        )
    )
    db.commit()
    return {"message": "外部节点记录已删除"}
