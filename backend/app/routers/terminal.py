import asyncio
import secrets
from contextlib import suppress
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.security import HTTPAuthorizationCredentials

from app.database import SessionLocal
from app.deps import get_current_admin, get_current_user
from app.routers.instances import _keys, _reject_external_aws_operation, _log, _exec_running
from app.security import decrypt_secret
from app.services import lightsail as ls, instance_maintenance, ssh_terminal
from app.services.remote_exec import RemoteExecError
from app.services import interactive_exec, command_audit
from app.schemas import InteractiveExecRequest
from pydantic import ValidationError
from app.services.traffic import get_setting

router = APIRouter(prefix="/instances", tags=["terminal"])
_active: dict[str, int] = {}
_command_sessions: dict[str, int] = {}


async def target(db, user, region, name, credential_id, mode):
    if mode not in {"saved", "aws"}:
        raise HTTPException(400, "不支持的 SSH 登录方式")
    _reject_external_aws_operation(db, user.id, region, name, credential_id, "SSH 终端")
    ak, sk, cred = _keys(user, credential_id)
    raw = await asyncio.to_thread(ls.get_instance, ak, sk, region, name)
    if ls._is_windows_platform(None, raw.get("blueprint_id")) or "freebsd" in (raw.get("blueprint_id") or "").lower():
        raise HTTPException(400, "SSH 终端仅支持 Linux 实例")
    if raw.get("state") != "running" or not raw.get("public_ip"):
        raise HTTPException(400, "实例须运行中且具有公网 IP")
    password, access = None, None
    if mode == "saved":
        setting = get_setting(db, user.id, region, name, cred.id)
        if not setting or not setting.root_password_enc:
            raise HTTPException(400, "未保存 root 密码，请切换 AWS 临时密钥登录")
        password = decrypt_secret(setting.root_password_enc)
    else:
        access = await asyncio.to_thread(instance_maintenance.temporary_access, ak, sk, region, name)
    return raw["public_ip"], password, access


@router.websocket("/{region}/{name}/terminal")
async def terminal(socket: WebSocket, region: str, name: str, credential_id: int | None = None):
    # Browser tokens travel in the first frame, never in URLs/access logs.
    origin = urlsplit(socket.headers.get("origin", ""))
    if origin.scheme not in {"http", "https"} or origin.netloc != socket.headers.get("host"):
        await socket.close(code=1008)
        return
    await socket.accept()
    session_id = None
    connection = None
    user_id = None
    try:
        auth = await asyncio.wait_for(socket.receive_json(), 8)
        if auth.get("type") != "auth" or not isinstance(auth.get("token"), str):
            raise HTTPException(401, "请重新登录平台")
        with SessionLocal() as db:
            user = get_current_admin(get_current_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials=auth["token"]), db))
            user_id = user.id
            if len(_active) + len(_command_sessions) >= 30 or list(_active.values()).count(user_id) >= 3:
                raise HTTPException(429, "终端连接数已达上限，请先关闭已有终端")
            session_id = secrets.token_hex(12)
            _active[session_id] = user_id
            cols, rows = ssh_terminal.dimensions(auth)
            host, password, access = await target(db, user, region, name, credential_id, auth.get("mode", "saved"))
        connection, username = await ssh_terminal.connect(host, password=password, access=access)
        password = access = None
        with SessionLocal() as db:
            _log(db, user_id, "ssh_terminal", region, name, "success", "已建立交互式 SSH 终端（不记录输入输出）")
            db.commit()
        await socket.send_json({"type": "ready", "username": username})
        await asyncio.wait_for(ssh_terminal.relay(socket, connection, cols, rows), 1200)
        await socket.send_json({"type": "closed", "message": "SSH 会话已结束"})
    except (WebSocketDisconnect, asyncio.CancelledError):
        pass
    except HTTPException as exc:
        with suppress(Exception):
            await socket.send_json({"type": "error", "message": str(exc.detail)})
    except (RemoteExecError, ls.LightsailError) as exc:
        with suppress(Exception):
            await socket.send_json({"type": "error", "message": exc.message})
    except asyncio.TimeoutError:
        with suppress(Exception):
            await socket.send_json({"type": "error", "message": "会话空闲或达到 20 分钟上限，请重新连接"})
    except Exception:
        with suppress(Exception):
            await socket.send_json({"type": "error", "message": "终端连接已中断，请检查连接后重试"})
    finally:
        if connection is not None:
            connection.close()
            with suppress(Exception):
                await connection.wait_closed()
        if session_id:
            _active.pop(session_id, None)
        with suppress(Exception):
            await socket.close()


@router.websocket("/{region}/{name}/interactive-exec")
async def interactive_command(socket: WebSocket, region: str, name: str, credential_id: int):
    origin = urlsplit(socket.headers.get("origin", ""))
    if origin.scheme not in {"http", "https"} or origin.netloc != socket.headers.get("host"):
        await socket.close(code=1008)
        return
    await socket.accept()
    session_id = key = connection = user_id = None
    outcome = "交互命令未执行或结果未确认"
    status = "error"
    try:
        auth = await asyncio.wait_for(socket.receive_json(), 8)
        if auth.get("type") != "auth" or not isinstance(auth.get("token"), str):
            raise HTTPException(401, "请重新登录平台")
        body = InteractiveExecRequest(**auth)
        if not body.command.strip():
            raise HTTPException(400, "命令不能为空")
        cols, rows = ssh_terminal.dimensions(auth)
        with SessionLocal() as db:
            user = get_current_admin(get_current_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials=auth["token"]), db))
            user_id = user.id
            _, _, cred = _keys(user, credential_id)
            if len(_active) + len(_command_sessions) >= 30 or list(_command_sessions.values()).count(user_id) >= 10:
                raise HTTPException(429, "交互任务已达并发上限，请等待现有任务结束")
            key = (user_id, cred.id, region, name)
            if key in _exec_running:
                key = None
                raise HTTPException(409, "该实例已有命令在执行，请等待结束")
            _exec_running.add(key)
            session_id = secrets.token_hex(12)
            _command_sessions[session_id] = user_id
            host, password, access = await target(db, user, region, name, credential_id, auth.get("mode", "saved"))
        connection, username = await ssh_terminal.connect(host, password=password, access=access)
        password = access = None
        # Observe a cancellation/disconnect received during AWS/SSH setup before executing.
        try:
            early = await asyncio.wait_for(socket.receive_json(), 0.01)
        except asyncio.TimeoutError:
            early = None
        if early is not None:
            if early.get("type") != "cancel":
                raise HTTPException(400, "请在设备就绪后再发送输入")
            outcome = "任务在启动命令前已取消"
            await socket.send_json({"type": "result", "exit_status": None, "timed_out": False, "interrupted": True, "message": outcome})
            return
        result = await interactive_exec.relay(socket, connection, body, cols, rows, as_root=username != "root")
        status = "success" if result["exit_status"] == 0 and not result["timed_out"] and not result["interrupted"] else "error"
        outcome = "交互命令超时，已请求中断" if result["timed_out"] else "交互命令已请求中断" if result["interrupted"] else f"交互命令结束，退出码 {result['exit_status']}"
        await socket.send_json({"type": "result", **result, "message": outcome})
    except (WebSocketDisconnect, asyncio.CancelledError):
        pass
    except HTTPException as exc:
        with suppress(Exception):
            await socket.send_json({"type": "error", "message": str(exc.detail)})
    except (RemoteExecError, ls.LightsailError) as exc:
        with suppress(Exception):
            await socket.send_json({"type": "error", "message": exc.message})
    except (ValidationError, ValueError):
        with suppress(Exception):
            await socket.send_json({"type": "error", "message": "交互参数无效：命令最多 8000 字符，超时为 10–1200 秒，输入最多 16384 字符"})
    except asyncio.TimeoutError:
        with suppress(Exception):
            await socket.send_json({"type": "error", "message": "连接或认证超时，执行状态未确认，请检查后再操作"})
    except Exception:
        with suppress(Exception):
            await socket.send_json({"type": "error", "message": "连接中断，执行结果未确认；请核对服务器，不要直接重复下发"})
    finally:
        if connection:
            connection.close()
            with suppress(Exception):
                await connection.wait_closed()
        if key:
            _exec_running.discard(key)
        if session_id:
            _command_sessions.pop(session_id, None)
        with suppress(Exception):
            await socket.close()
        if user_id and session_id:
            await asyncio.to_thread(_audit_interactive, user_id, region, name, status, outcome)


def _audit_interactive(user_id, region, name, status, outcome):
    command_audit.record(user_id, "interactive_exec", region, name, status, outcome + "（不记录正文、输入或输出）")
