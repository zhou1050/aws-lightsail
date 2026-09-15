import ipaddress
import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.deps import get_current_admin
from app.models import (
    AwsCredential,
    DnsmgrConfig,
    InstanceSetting,
    NotificationConfig,
    OperationLog,
    User,
    Xiaov2boardConfig,
)
from app.schemas import (
    DnsRecordPoint,
    DnsmgrConfigOut,
    DnsmgrConfigUpdate,
    NotificationConfigOut,
    NotificationConfigUpdate,
    V2NodeBatchDelete,
    V2NodeCreate,
    V2NodeUpdate,
    Xiaov2boardConfigOut,
    Xiaov2boardConfigUpdate,
    v2node_create_submit_contract,
)
from app.security import encrypt_secret
from app.services import dnsmgr, notifications, sni_library, xiaov2board
from app.services import lightsail as ls
from app.services.traffic import get_credential_keys

router = APIRouter(prefix="/integrations", tags=["integrations"])
logger = logging.getLogger(__name__)


def _public_config(db: Session) -> Xiaov2boardConfigOut:
    row = db.query(Xiaov2boardConfig).filter(Xiaov2boardConfig.id == 1).first()
    if row:
        return Xiaov2boardConfigOut(
            configured=xiaov2board.is_configured(),
            enabled=bool(row.enabled),
            base_url=row.base_url,
            admin_path=row.admin_path,
            email=row.email,
            password_set=bool(row.password_enc),
            server_token_set=bool(getattr(row, "server_token_enc", None)),
            verify_ssl=bool(row.verify_ssl),
            orphan_exclude_tags=getattr(row, "orphan_exclude_tags", "relay") or "",
            source="database",
            updated_at=row.updated_at,
        )
    settings = get_settings()
    password_set = bool(settings.xiaov2board_password)
    return Xiaov2boardConfigOut(
        configured=xiaov2board.is_configured(),
        enabled=True,
        base_url=settings.xiaov2board_url,
        admin_path=settings.xiaov2board_admin_path,
        email=settings.xiaov2board_email,
        password_set=password_set,
        server_token_set=False,
        verify_ssl=settings.xiaov2board_verify_ssl,
        orphan_exclude_tags="relay",
        source="environment" if any(
            (
                settings.xiaov2board_url,
                settings.xiaov2board_admin_path,
                settings.xiaov2board_email,
                settings.xiaov2board_password,
            )
        ) else "none",
    )


@router.get("/xiaov2board/status")
def xiaov2board_status(
    _: User = Depends(get_current_admin), db: Session = Depends(get_db)
) -> Xiaov2boardConfigOut:
    return _public_config(db)


@router.get("/xiaov2board/config", response_model=Xiaov2boardConfigOut)
def get_xiaov2board_config(
    _: User = Depends(get_current_admin), db: Session = Depends(get_db)
) -> Xiaov2boardConfigOut:
    return _public_config(db)


@router.put("/xiaov2board/config", response_model=Xiaov2boardConfigOut)
def save_xiaov2board_config(
    body: Xiaov2boardConfigUpdate,
    user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> Xiaov2boardConfigOut:
    row = db.query(Xiaov2boardConfig).filter(Xiaov2boardConfig.id == 1).first()
    if body.password:
        password_enc = encrypt_secret(body.password)
    elif row and row.password_enc:
        password_enc = row.password_enc
    else:
        fallback_password = get_settings().xiaov2board_password
        if not fallback_password:
            raise HTTPException(status_code=400, detail="首次保存时必须填写面板密码")
        password_enc = encrypt_secret(fallback_password)
    if body.server_token:
        server_token_enc = encrypt_secret(body.server_token)
    elif row and row.server_token_enc:
        server_token_enc = row.server_token_enc
    else:
        server_token_enc = None

    if row is None:
        row = Xiaov2boardConfig(
            id=1,
            enabled=body.enabled,
            base_url=body.base_url,
            admin_path=body.admin_path,
            email=body.email,
            password_enc=password_enc,
            server_token_enc=server_token_enc,
            verify_ssl=body.verify_ssl,
            orphan_exclude_tags=body.orphan_exclude_tags,
        )
    else:
        row.enabled = body.enabled
        row.base_url = body.base_url
        row.admin_path = body.admin_path
        row.email = body.email
        row.password_enc = password_enc
        row.server_token_enc = server_token_enc
        row.verify_ssl = body.verify_ssl
        row.orphan_exclude_tags = body.orphan_exclude_tags
        row.updated_at = datetime.now(timezone.utc)
    db.add(row)
    db.add(
        OperationLog(
            user_id=user.id,
            action="save_xiaov2board_config",
            status="success",
            message=f"enabled={body.enabled}; url={body.base_url}",
        )
    )
    db.commit()
    return _public_config(db)


@router.post("/xiaov2board/test")
def test_xiaov2board_config(_: User = Depends(get_current_admin)) -> dict:
    try:
        nodes = xiaov2board.list_nodes()
    except xiaov2board.Xiaov2boardError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "success": True,
        "message": f"连接成功，读取到 {len(nodes)} 个可绑定节点",
        "nodes": nodes,
    }


def _public_dnsmgr_config(db: Session) -> DnsmgrConfigOut:
    row = db.query(DnsmgrConfig).filter(DnsmgrConfig.id == 1).first()
    if row is None:
        return DnsmgrConfigOut(
            configured=False,
            enabled=False,
            base_url="",
            uid=None,
            apikey_set=False,
        )
    return DnsmgrConfigOut(
        configured=dnsmgr.is_configured(),
        enabled=bool(row.enabled),
        base_url=row.base_url,
        uid=int(row.uid),
        apikey_set=bool(row.apikey_enc),
        updated_at=row.updated_at,
    )


@router.get("/dnsmgr/config", response_model=DnsmgrConfigOut)
def get_dnsmgr_config(
    _: User = Depends(get_current_admin), db: Session = Depends(get_db)
) -> DnsmgrConfigOut:
    return _public_dnsmgr_config(db)


@router.put("/dnsmgr/config", response_model=DnsmgrConfigOut)
def save_dnsmgr_config(
    body: DnsmgrConfigUpdate,
    user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> DnsmgrConfigOut:
    row = db.query(DnsmgrConfig).filter(DnsmgrConfig.id == 1).first()
    if body.apikey:
        apikey_enc = encrypt_secret(body.apikey)
    elif row and row.apikey_enc:
        apikey_enc = row.apikey_enc
    else:
        raise HTTPException(status_code=400, detail="首次保存时必须填写 dnsmgr API Key")

    if row is None:
        row = DnsmgrConfig(
            id=1,
            enabled=body.enabled,
            base_url=body.base_url,
            uid=body.uid,
            apikey_enc=apikey_enc,
        )
    else:
        row.enabled = body.enabled
        row.base_url = body.base_url
        row.uid = body.uid
        row.apikey_enc = apikey_enc
        row.updated_at = datetime.now(timezone.utc)
    db.add(row)
    db.add(
        OperationLog(
            user_id=user.id,
            action="save_dnsmgr_config",
            status="success",
            message=f"enabled={body.enabled}; url={body.base_url}; uid={body.uid}",
        )
    )
    db.commit()
    return _public_dnsmgr_config(db)


@router.post("/dnsmgr/test")
def test_dnsmgr_config(_: User = Depends(get_current_admin)) -> dict:
    try:
        domains = dnsmgr.list_domains()
    except dnsmgr.DnsmgrError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "success": True,
        "message": f"连接成功，读取到 {len(domains)} 个域名",
        "domains": domains,
    }


@router.get("/dnsmgr/domains")
def list_dnsmgr_domains(_: User = Depends(get_current_admin)) -> dict:
    try:
        domains = dnsmgr.list_domains()
    except dnsmgr.DnsmgrError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"domains": domains}


@router.get("/dnsmgr/domains/{domain_id}/records")
def list_dnsmgr_records(
    domain_id: int, _: User = Depends(get_current_admin)
) -> dict:
    try:
        records = dnsmgr.list_records(domain_id)
    except dnsmgr.DnsmgrError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"records": records}


@router.post("/dnsmgr/records/point")
def point_dnsmgr_record(
    body: DnsRecordPoint,
    user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> dict:
    """Point one managed hostname at an IPv4 address; never silently repoint a live record."""
    try:
        target_ip = str(ipaddress.IPv4Address(body.ip.strip()))
    except ipaddress.AddressValueError as exc:
        raise HTTPException(status_code=400, detail="解析目标必须是有效的 IPv4 地址") from exc
    try:
        binding = dnsmgr.split_fqdn(body.fqdn)
        existing = dnsmgr.existing_a_records(binding["host"], binding)
    except dnsmgr.DnsmgrError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    values = [dnsmgr.record_value_text(record).strip() for record in existing]
    if existing and all(value == target_ip for value in values):
        return {"changed": False, "host": binding["host"], "new_value": target_ip}
    if existing and not body.confirm_overwrite:
        raise HTTPException(
            status_code=409,
            detail=(
                f"{binding['host']} 已有 A 记录指向 {'、'.join(values)}，"
                f"如确认改指向 {target_ip} 请勾选确认"
            ),
        )
    try:
        result = dnsmgr.ensure_record_points_to_ip(binding["host"], target_ip)
    except dnsmgr.DnsmgrError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.add(
        OperationLog(
            user_id=user.id,
            action="dnsmgr_record_point",
            target=binding["host"],
            status="success",
            message=f"A 记录 {'、'.join(values) or '（新建）'} -> {target_ip}",
        )
    )
    db.commit()
    return {"changed": True, **result}


@router.get("/xiaov2board/v2nodes/{node_id}/instance-ip")
def v2node_bound_instance_ip(
    node_id: int,
    user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> dict:
    """Public IP of the instance (or external node) bound to one v2node, for DNS targets."""
    setting = (
        db.query(InstanceSetting)
        .filter(
            InstanceSetting.xiaov2board_node_type == "v2node",
            InstanceSetting.xiaov2board_node_id == int(node_id),
        )
        .first()
    )
    if setting is None:
        return {"bound": False, "public_ip": None}
    base = {"bound": True, "region": setting.region, "name": setting.instance_name}
    if setting.credential_id is None:
        host = str(setting.external_host or "").strip()
        try:
            ipaddress.IPv4Address(host)
        except ipaddress.AddressValueError:
            return {**base, "public_ip": None, "error": "外部节点的探测地址不是 IPv4"}
        return {**base, "public_ip": host, "source": "external"}
    credential = db.query(AwsCredential).filter(AwsCredential.id == setting.credential_id).first()
    if credential is None:
        return {**base, "public_ip": None, "error": "实例绑定的 AWS 凭证不存在"}
    try:
        access_key, secret_key = get_credential_keys(credential)
        raw = ls.get_instance(access_key, secret_key, setting.region, setting.instance_name)
    except Exception as exc:  # noqa: BLE001
        return {**base, "public_ip": None, "error": f"读取实例公网 IP 失败: {exc}"}
    return {**base, "public_ip": raw.get("public_ip"), "source": "aws"}


@router.post("/xiaov2board/nodes/{node_type}/{node_id}/{action}")
def manage_xiaov2board_node(
    node_type: str,
    node_id: int,
    action: str,
    user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> dict:
    try:
        if action == "disable":
            result = xiaov2board.set_node_enabled(node_type, node_id, False)
        elif action == "enable":
            result = xiaov2board.set_node_enabled(node_type, node_id, True)
        elif action == "delete":
            result = xiaov2board.delete_node(node_type, node_id)
        else:
            raise HTTPException(status_code=400, detail="节点操作必须是 enable、disable 或 delete")
    except xiaov2board.Xiaov2boardError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.add(
        OperationLog(
            user_id=user.id,
            action=f"panel_node_{action}",
            target=f"{node_type}#{node_id}",
            status="success",
        )
    )
    db.commit()
    return {"message": f"节点已{ {'enable': '启用', 'disable': '停用', 'delete': '删除'}[action] }", **result}


@router.post("/xiaov2board/v2nodes")
def create_xiaov2board_v2node(
    body: V2NodeCreate,
    user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> dict:
    try:
        result = xiaov2board.create_node(**body.model_dump(exclude_none=True))
    except xiaov2board.Xiaov2boardError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.add(
        OperationLog(
            user_id=user.id,
            action="panel_v2node_create",
            target=body.name,
            status="success",
        )
    )
    db.commit()
    return {"message": "v2node 已创建", **result}


@router.post("/xiaov2board/v2node-templates")
def create_xiaov2board_v2node_template(
    body: V2NodeCreate,
    user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> dict:
    try:
        result = xiaov2board.create_template(**body.model_dump(exclude_none=True))
    except xiaov2board.Xiaov2boardError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.add(
        OperationLog(
            user_id=user.id,
            action="panel_v2node_create",
            target=body.name,
            status="success",
            message="已保存为 v2node 模板",
        )
    )
    db.commit()
    return {"message": "v2node 模板已创建", **result}


@router.put("/xiaov2board/v2node-templates/{template_id}")
def update_xiaov2board_v2node_template(
    template_id: int,
    body: V2NodeCreate,
    user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> dict:
    try:
        result = xiaov2board.update_template(
            template_id, **body.model_dump(exclude_none=True)
        )
    except xiaov2board.Xiaov2boardError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.add(
        OperationLog(
            user_id=user.id,
            action="panel_v2node_update",
            target=f"v2node-template#{template_id}",
            status="success",
            message="已更新 v2node 模板",
        )
    )
    db.commit()
    return {"message": "v2node 模板已更新", **result}


@router.patch("/xiaov2board/v2nodes/{node_id}")
def update_xiaov2board_v2node(
    node_id: int,
    body: V2NodeUpdate,
    user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> dict:
    try:
        result = xiaov2board.update_node(
            node_id, **body.model_dump(exclude_unset=True)
        )
    except xiaov2board.Xiaov2boardError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.add(
        OperationLog(
            user_id=user.id,
            action="panel_v2node_update",
            target=f"v2node#{node_id}",
            status="success",
        )
    )
    try:
        sni_library.release_stale_bindings(
            db, xiaov2board.list_nodes(), only_node=("v2node", node_id)
        )
    except Exception as exc:  # noqa: BLE001 - the update itself already succeeded
        logger.warning("更新 v2node#%s 后检查 SNI 绑定失败，留给定时巡检: %s", node_id, exc)
    db.commit()
    return {"message": "v2node 已更新", **result}


@router.post("/xiaov2board/v2nodes/batch-delete")
def batch_delete_xiaov2board_v2nodes(
    body: V2NodeBatchDelete,
    user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> dict:
    succeeded: list[int] = []
    failed: list[dict[str, str | int]] = []
    for node_id in body.ids:
        try:
            xiaov2board.delete_node("v2node", node_id)
        except Exception as exc:  # noqa: BLE001 - one failed item must not abort the batch
            failed.append({"id": node_id, "error": str(exc)})
            db.add(
                OperationLog(
                    user_id=user.id,
                    action="panel_v2node_delete",
                    target=f"v2node#{node_id}",
                    status="error",
                    message=str(exc),
                )
            )
        else:
            succeeded.append(node_id)
            sni_library.release_bindings_for_node(db, "v2node", node_id, "节点已删除")
            db.add(
                OperationLog(
                    user_id=user.id,
                    action="panel_v2node_delete",
                    target=f"v2node#{node_id}",
                    status="success",
                )
            )
    db.commit()
    return {
        "message": f"批量删除完成：成功 {len(succeeded)}，失败 {len(failed)}",
        "succeeded": succeeded,
        "failed": failed,
    }


@router.post("/xiaov2board/v2nodes/{node_id}/copy")
def copy_xiaov2board_v2node(
    node_id: int,
    user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> dict:
    try:
        result = xiaov2board.copy_node(node_id)
    except xiaov2board.Xiaov2boardError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.add(
        OperationLog(
            user_id=user.id,
            action="panel_v2node_copy",
            target=f"v2node#{node_id}",
            status="success",
        )
    )
    db.commit()
    return {"message": "v2node 已复制（默认停用）", **result}


@router.delete("/xiaov2board/v2nodes/{node_id}")
def delete_xiaov2board_v2node(
    node_id: int,
    user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> dict:
    try:
        result = xiaov2board.delete_node("v2node", node_id)
    except xiaov2board.Xiaov2boardError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    sni_library.release_bindings_for_node(db, "v2node", node_id, "节点已删除")
    db.add(
        OperationLog(
            user_id=user.id,
            action="panel_v2node_delete",
            target=f"v2node#{node_id}",
            status="success",
        )
    )
    db.commit()
    return {"message": "v2node 已删除", **result}


def _public_notification_config(db: Session) -> NotificationConfigOut:
    row = db.query(NotificationConfig).filter(NotificationConfig.id == 1).first()
    if row is None:
        return NotificationConfigOut(
            configured=False,
            enabled=False,
            provider="generic",
            webhook_url_set=False,
        )
    return NotificationConfigOut(
        configured=bool(row.webhook_url_enc),
        enabled=bool(row.enabled),
        provider=row.provider,
        webhook_url_set=bool(row.webhook_url_enc),
        updated_at=row.updated_at,
    )


@router.get("/notifications/config", response_model=NotificationConfigOut)
def get_notification_config(
    _: User = Depends(get_current_admin), db: Session = Depends(get_db)
) -> NotificationConfigOut:
    return _public_notification_config(db)


@router.put("/notifications/config", response_model=NotificationConfigOut)
def save_notification_config(
    body: NotificationConfigUpdate,
    user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> NotificationConfigOut:
    row = db.query(NotificationConfig).filter(NotificationConfig.id == 1).first()
    if body.webhook_url:
        webhook_url_enc = encrypt_secret(body.webhook_url)
    elif row and row.webhook_url_enc:
        webhook_url_enc = row.webhook_url_enc
    else:
        raise HTTPException(status_code=400, detail="首次保存时必须填写 Webhook 地址")
    if row is None:
        row = NotificationConfig(
            id=1,
            enabled=body.enabled,
            provider=body.provider,
            webhook_url_enc=webhook_url_enc,
        )
    else:
        row.enabled = body.enabled
        row.provider = body.provider
        row.webhook_url_enc = webhook_url_enc
        row.updated_at = datetime.now(timezone.utc)
    db.add(row)
    db.add(
        OperationLog(
            user_id=user.id,
            action="save_notification_config",
            status="success",
            message=f"enabled={body.enabled}; provider={body.provider}",
        )
    )
    db.commit()
    return _public_notification_config(db)


@router.post("/notifications/test")
def test_notification_config(_: User = Depends(get_current_admin)) -> dict:
    try:
        notifications.test_notification()
    except notifications.NotificationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"success": True, "message": "测试通知已发送"}


@router.get("/xiaov2board/nodes")
def xiaov2board_nodes(
    user: User = Depends(get_current_admin), db: Session = Depends(get_db)
) -> dict:
    try:
        nodes = xiaov2board.list_nodes()
    except xiaov2board.Xiaov2boardError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    bindings = {
        (setting.xiaov2board_node_type, setting.xiaov2board_node_id): {
            "region": setting.region,
            "name": setting.instance_name,
        }
        for setting in db.query(InstanceSetting)
        .filter(
            InstanceSetting.user_id == user.id,
            InstanceSetting.xiaov2board_node_type.is_not(None),
            InstanceSetting.xiaov2board_node_id.is_not(None),
        )
        .all()
    }
    enriched_nodes = []
    for node in nodes:
        is_template = node.get("type") == "v2node" and xiaov2board.is_template_node(node)
        enriched_nodes.append(
            {
                **node,
                "is_template": is_template,
                "bound_instance": bindings.get((node.get("type"), node.get("id"))),
                "config_health": (
                    xiaov2board.inspect_v2node_config(
                        node, template_mode=is_template
                    )
                    if node.get("type") == "v2node"
                    else None
                ),
                "template_requirements": (
                    xiaov2board.template_requirements(node) if is_template else None
                ),
            }
        )
    nodes = enriched_nodes
    return {"configured": True, "nodes": nodes}


@router.get("/xiaov2board/v2node-form-capabilities")
def xiaov2board_v2node_form_capabilities(
    _: User = Depends(get_current_admin),
) -> dict:
    return {
        **xiaov2board.v2node_form_capability_catalog(),
        "submit_contract": v2node_create_submit_contract(),
    }
