"""Enroll AWS Lightsail and third-party hosts in the same server operations view."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
from threading import Lock
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import or_
from sqlalchemy.orm import Session
from urllib.parse import urlsplit

from app.database import SessionLocal, get_db
from app.deps import get_current_admin, get_current_user
from app.models import InstanceSetting, OperationLog, ServerOpsProfile, User
from app.routers.credentials import _owned_credential
from app.routers.external_nodes import _confirm_panel_node, _duplicate_name, _normalize_host, _owned_external, _validate_panel_binding
from app.security import decrypt_secret, encrypt_secret
from app.services import instance_maintenance, lightsail, notifications, server_ops, ssh_terminal
from app.services.operation_locks import instance_operation_lock
from app.services.remote_exec import RemoteExecError
from fastapi.security import HTTPAuthorizationCredentials

router = APIRouter(prefix="/server-ops", tags=["server-ops"])
_enrollment_lock = Lock()
_terminal_slots = Lock()
_terminal_count = 0
PERIOD_MINUTES = 5


class Target(BaseModel):
    source: Literal["aws", "external"]
    external_id: int | None = Field(default=None, gt=0)
    credential_id: int | None = Field(default=None, gt=0)
    region: str = Field(default="第三方", min_length=1, max_length=32)
    name: str = Field(default="", max_length=128)
    host: str | None = Field(default=None, max_length=255)
    port: int = Field(default=22, ge=1, le=65535)


class CertificateTarget(BaseModel):
    port: int = Field(ge=1, le=65535)
    name: str = Field(min_length=1, max_length=253)


class Enrollment(Target):
    username: str = Field(default="root", pattern=r"^[a-zA-Z_][a-zA-Z0-9_.-]{0,63}$")
    password: SecretStr | None = Field(default=None, max_length=1024)
    aws_auth: Literal["saved", "aws"] = "saved"
    fingerprint: str = Field(pattern=r"^SHA256:[a-zA-Z0-9+/]{43}$")
    node_id: int | None = Field(default=None, gt=0)
    scheduled: bool = False
    tls: list[CertificateTarget] = Field(default_factory=list, max_length=5)


class ConfirmBBR(BaseModel):
    confirmed: Literal[True]


def owned(db, user_id, profile_id):
    result = db.query(ServerOpsProfile, InstanceSetting).join(
        InstanceSetting, InstanceSetting.id == ServerOpsProfile.setting_id
    ).filter(ServerOpsProfile.id == profile_id, InstanceSetting.user_id == user_id).first()
    if result is None:
        raise HTTPException(404, "运维记录不存在")
    return result


def aws_target(db, user, credential_id, region, name):
    if credential_id is None or not name.strip():
        raise HTTPException(422, "请选择 AWS 实例")
    _, ak, sk = _owned_credential(db, user, credential_id)
    raw = lightsail.get_instance(ak, sk, region, name)
    blueprint = (raw.get("blueprint_id") or "").lower()
    if lightsail._is_windows_platform(None, blueprint) or "freebsd" in blueprint:
        raise HTTPException(400, "当前只支持 Linux 实例")
    if raw.get("state") != "running" or not raw.get("public_ip"):
        raise HTTPException(409, "AWS 实例须运行中且具有公网 IP")
    return raw["public_ip"], ak, sk


def endpoint(db, user, body):
    if body.source == "aws":
        host, ak, sk = aws_target(db, user, body.credential_id, body.region, body.name)
        setting = db.query(InstanceSetting).filter_by(
            user_id=user.id, credential_id=body.credential_id, region=body.region, instance_name=body.name
        ).first()
        return host, 22, setting, ak, sk
    if body.external_id:
        setting = _owned_external(db, user.id, body.external_id)
        return _normalize_host(setting.external_host or ""), body.port, setting, None, None
    return _normalize_host(body.host or ""), body.port, None, None, None


def public(profile, setting):
    checked = profile.checked_at
    return {
        "id": profile.id, "source": "aws" if setting.credential_id else "external",
        "external_id": setting.id if setting.credential_id is None else None,
        "credential_id": setting.credential_id, "region": setting.region, "name": setting.instance_name,
        "host": setting.external_host, "port": profile.ssh_port, "username": profile.ssh_user,
        "fingerprint": profile.fingerprint, "aws_auth": profile.aws_auth, "scheduled": profile.scheduled,
        "tls": json.loads(profile.tls_json), "node_id": setting.xiaov2board_node_id,
        "node_type": setting.xiaov2board_node_type,
        "checked_at": checked.replace(tzinfo=timezone.utc).isoformat() if checked else None,
        "summary": json.loads(profile.summary_json) if profile.summary_json else None,
    }


def connection_options(db, user, profile, setting):
    if setting.credential_id:
        host, ak, sk = aws_target(db, user, setting.credential_id, setting.region, setting.instance_name)
        if profile.aws_auth == "aws":
            access = instance_maintenance.temporary_access(ak, sk, setting.region, setting.instance_name)
            return (host, 22, access.get("username"), None, profile.fingerprint, access)
        if not setting.root_password_enc:
            raise RemoteExecError("AWS 实例没有已保存的 root 密码，请改用 AWS 临时密钥。")
        return (host, 22, "root", decrypt_secret(setting.root_password_enc), profile.fingerprint, None)
    if not profile.password_enc or not setting.external_host:
        raise RemoteExecError("第三方服务器缺少 SSH 登录信息，请重新接入。")
    if setting.external_host != profile.enrolled_host:
        raise RemoteExecError("第三方 SSH 地址已更改，请重新核对指纹并接入。")
    return (setting.external_host, profile.ssh_port, profile.ssh_user,
            decrypt_secret(profile.password_enc), profile.fingerprint, None)


@router.get("")
def list_profiles(user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    rows = db.query(ServerOpsProfile, InstanceSetting).join(
        InstanceSetting, InstanceSetting.id == ServerOpsProfile.setting_id
    ).filter(InstanceSetting.user_id == user.id).all()
    return [public(profile, setting) for profile, setting in rows]


@router.post("/fingerprint")
def get_fingerprint(body: Target, user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    try:
        host, port, _, _, _ = endpoint(db, user, body)
        return {"fingerprint": asyncio.run(server_ops.fingerprint(host, port))}
    except (RemoteExecError, lightsail.LightsailError) as exc:
        raise HTTPException(400, exc.message) from exc


@router.post("/enroll")
def enroll(body: Enrollment, user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    # Serializes preflight/ownership changes for the single administrator deployment.
    if not _enrollment_lock.acquire(blocking=False):
        raise HTTPException(409, "另一个接入正在验证，请稍后重试")
    try:
        host, port, setting, ak, sk = endpoint(db, user, body)
        profile = db.query(ServerOpsProfile).filter_by(setting_id=setting.id).first() if setting else None
        node_id = body.node_id if "node_id" in body.model_fields_set else setting.xiaov2board_node_id if setting else None
        node_type = ("v2node" if "node_id" in body.model_fields_set else setting.xiaov2board_node_type if setting else None) if node_id else None
        _validate_panel_binding(db, user.id, node_type, node_id, setting.id if setting else None, False)
        _confirm_panel_node(node_type, node_id)
        password, access, username = None, None, body.username
        if body.source == "aws":
            if body.aws_auth == "aws":
                access = instance_maintenance.temporary_access(ak, sk, body.region, body.name)
                username = access.get("username")
            else:
                if setting is None or not setting.root_password_enc:
                    raise HTTPException(400, "AWS 实例没有已保存的 root 密码，请选择临时密钥")
                password, username = decrypt_secret(setting.root_password_enc), "root"
        elif body.password and body.password.get_secret_value():
            password = body.password.get_secret_value()
        elif profile and profile.password_enc and profile.enrolled_host == host and profile.fingerprint == body.fingerprint:
            password = decrypt_secret(profile.password_enc)
        else:
            raise HTTPException(422, "请输入第三方服务器 SSH 密码")
        tls = [{"port": item.port, "name": _normalize_host(item.name)} for item in body.tls]
        if not setting:
            name = body.name.strip()
            if not name:
                raise HTTPException(422, "请输入服务器名称")
            if body.source == "external" and _duplicate_name(db, user.id, body.region, name):
                raise HTTPException(409, "该归属下已存在同名外部节点，请从列表接入")
            setting = InstanceSetting(user_id=user.id, region=body.region, instance_name=name,
                                      credential_id=body.credential_id if body.source == "aws" else None,
                                      external_host=host if body.source == "external" else None)
        async def verify():
            async with server_ops.connect(host, port, username, password, body.fingerprint, access) as conn:
                code, system = await server_ops.read(conn, "uname -s")
                if code != 0 or system != "Linux":
                    raise RemoteExecError("此入口只接入 Linux 主机")
        asyncio.run(verify())
        setting.xiaov2board_node_id, setting.xiaov2board_node_type = node_id, node_type
        db.add(setting)
        db.flush()
        if profile is None:
            profile = ServerOpsProfile(setting_id=setting.id)
        profile.enrolled_host, profile.ssh_port, profile.ssh_user = host, port, username
        profile.password_enc = encrypt_secret(password) if body.source == "external" else None
        profile.fingerprint, profile.aws_auth = body.fingerprint, body.aws_auth
        profile.scheduled, profile.tls_json = body.scheduled, json.dumps(tls)
        profile.summary_json, profile.checked_at = None, None
        db.add(profile)
        db.commit()
        return public(profile, setting)
    except (RemoteExecError, lightsail.LightsailError, TimeoutError) as exc:
        raise HTTPException(400, getattr(exc, "message", "SSH 验证超时")) from exc
    finally:
        _enrollment_lock.release()


def execute(db, user, profile_id, *, include_logs=False, bbr=False, notify=True):
    profile, setting = owned(db, user.id, profile_id)
    lock = instance_operation_lock(user.id, setting.credential_id or 0, setting.region, setting.instance_name)
    if not lock.acquire(blocking=False):
        raise HTTPException(409, "该服务器正在执行其他运维操作")
    try:
        try:
            options = connection_options(db, user, profile, setting)
            tls = json.loads(profile.tls_json)
            async def work():
                async with asyncio.timeout(70):
                    async with server_ops.connect(*options) as conn:
                        if bbr:
                            return await server_ops.enable_bbr(conn)
                        return await server_ops.diagnose(conn, options[0], tls, include_logs)
            report = asyncio.run(work())
        except (RemoteExecError, lightsail.LightsailError, HTTPException, TimeoutError) as exc:
            reason = getattr(exc, "message", getattr(exc, "detail", "SSH 操作超时"))
            if bbr:
                raise HTTPException(400, reason) from exc
            report = {"ssh": "error", "error": reason, "units": [], "certificates": []}
        if bbr:
            db.add(OperationLog(user_id=user.id, action="server_bbr", region=setting.region,
                                target=setting.instance_name, status="success", message="已确认 BBR 生效"))
            db.commit()
            return report
        report["binding"] = {"id": setting.xiaov2board_node_id, "type": setting.xiaov2board_node_type}
        summary = {key: value for key, value in report.items() if key != "listeners"}
        summary["units"] = [{key: value for key, value in unit.items() if key != "log"} for unit in report["units"]]
        alerts = []
        if summary["ssh"] != "ok":
            alerts.append(str(summary["error"]))
        if summary.get("service_scan") == "unavailable":
            alerts.append("无法读取 systemd 服务")
        if summary.get("service_scan") == "ok" and not summary["units"]:
            alerts.append("未发现 v2node／V2bX 服务")
        alerts += [item["unit"] + " 未运行" for item in summary["units"] if item["state"] != "active"]
        alerts += [item["unit"] + " 近期日志命中异常关键词" for item in summary["units"] if item["log_matches"]]
        alerts += [str(item["port"]) + " / " + item["name"] + " TLS " + item["status"] for item in summary["certificates"] if item["status"] != "valid"]
        previous = json.loads(profile.summary_json or "{}").get("alerts", [])
        summary["alerts"] = report["alerts"] = alerts
        profile.summary_json = json.dumps(summary)
        profile.checked_at = datetime.now(timezone.utc)
        db.commit()
        if notify and not include_logs and alerts and alerts != previous:
            notifications.send_notification("server_diagnostics", "服务器巡检异常", setting.instance_name + "：" + "；".join(alerts), {})
        return report
    finally:
        lock.release()


@router.post("/{profile_id}/diagnose")
def diagnose(profile_id: int, response: Response, user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    return execute(db, user, profile_id, include_logs=True)


@router.post("/{profile_id}/bbr")
def bbr(profile_id: int, body: ConfirmBBR, user: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    return execute(db, user, profile_id, bbr=True)


@router.websocket("/{profile_id}/terminal")
async def terminal(websocket: WebSocket, profile_id: int):
    global _terminal_count
    origin = urlsplit(websocket.headers.get("origin", ""))
    if origin.scheme not in {"http", "https"} or origin.netloc != websocket.headers.get("host"):
        await websocket.close(code=1008)
        return
    await websocket.accept()
    reserved = False
    try:
        auth = await asyncio.wait_for(websocket.receive_json(), 8)
        if auth.get("type") != "auth" or not isinstance(auth.get("token"), str):
            raise HTTPException(401, "请重新登录平台")
        def resolve():
            with SessionLocal() as db:
                user = get_current_admin(get_current_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials=auth["token"]), db))
                profile, setting = owned(db, user.id, profile_id)
                return connection_options(db, user, profile, setting)
        options = await asyncio.to_thread(resolve)
        with _terminal_slots:
            if _terminal_count >= 3:
                raise HTTPException(429, "终端连接数已达上限")
            _terminal_count += 1
            reserved = True
        cols, rows = ssh_terminal.dimensions(auth)
        async with server_ops.connect(*options) as conn:
            await websocket.send_json({"type": "ready", "username": options[2]})
            await asyncio.wait_for(ssh_terminal.relay(websocket, conn, cols, rows), 1200)
        await websocket.send_json({"type": "closed", "message": "SSH 会话已结束"})
    except WebSocketDisconnect:
        return
    except (HTTPException, RemoteExecError, lightsail.LightsailError, TimeoutError, ValueError) as exc:
        try:
            await websocket.send_json({"type": "error", "message": str(getattr(exc, "detail", getattr(exc, "message", "SSH 会话超时或参数无效")))})
        except (RuntimeError, WebSocketDisconnect):
            pass
    finally:
        if reserved:
            with _terminal_slots:
                _terminal_count -= 1
        try:
            await websocket.close()
        except (RuntimeError, WebSocketDisconnect):
            pass


def run_scheduled():
    threshold = datetime.now(timezone.utc) - timedelta(minutes=PERIOD_MINUTES)
    with SessionLocal() as db:
        due = db.query(ServerOpsProfile.id, InstanceSetting.user_id).join(
            InstanceSetting, InstanceSetting.id == ServerOpsProfile.setting_id
        ).filter(ServerOpsProfile.scheduled.is_(True),
                 or_(ServerOpsProfile.checked_at.is_(None), ServerOpsProfile.checked_at <= threshold)
        ).order_by(ServerOpsProfile.checked_at, ServerOpsProfile.id).limit(24).all()
    def check(item):
        profile_id, user_id = item
        try:
            with SessionLocal() as db:
                user = db.get(User, user_id)
                if user and user.is_admin:
                    execute(db, user, profile_id)
        except HTTPException:
            pass
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(check, due))

