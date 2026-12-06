"""Interactive SSH bridge. Never persist terminal data, tokens or credentials."""
import asyncio

import asyncssh
from fastapi import WebSocket

from app.services.remote_exec import RemoteExecError


def dimensions(message: dict) -> tuple[int, int]:
    cols, rows = message.get("cols", 100), message.get("rows", 30)
    if type(cols) is not int or type(rows) is not int or not 20 <= cols <= 500 or not 5 <= rows <= 200:
        raise ValueError("终端尺寸无效")
    return cols, rows


async def connect(host: str, *, password: str | None, access: dict | None):
    options = dict(host=host, known_hosts=None, agent_path=None, connect_timeout=10, login_timeout=10)
    if access is not None:
        if not access.get("privateKey") or not access.get("certKey") or not access.get("username"):
            raise RemoteExecError("AWS 未返回完整的临时 SSH 密钥")
        options.update(username=access["username"], client_keys=[(asyncssh.import_private_key(access["privateKey"]), asyncssh.import_certificate(access["certKey"]))])
    else:
        options.update(username="root", password=password, client_keys=None)
    try:
        return await asyncio.wait_for(asyncssh.connect(**options), 20), options["username"]
    except asyncssh.PermissionDenied as exc:
        raise RemoteExecError("SSH 认证失败。已保存密码可能失效或 root 登录被禁用，可切换 AWS 临时密钥后重试。") from exc
    except (asyncio.TimeoutError, OSError, asyncssh.Error) as exc:
        raise RemoteExecError("SSH 连接失败，请检查运行状态、22 端口、防火墙与网络。") from exc


async def relay(socket: WebSocket, connection, cols: int, rows: int):
    async with connection:
        process = await connection.create_process(term_type="xterm-256color", term_size=(cols, rows), encoding="utf-8", errors="replace")
        async def output(reader):
            while True:
                chunk = await reader.read(4096)
                if not chunk:
                    return
                await socket.send_json({"type": "output", "data": chunk})
        async def input_():
            while True:
                message = await asyncio.wait_for(socket.receive_json(), 300)
                if message.get("type") == "input":
                    data = message.get("data")
                    if not isinstance(data, str) or len(data) > 16384:
                        raise ValueError("终端输入过大")
                    process.stdin.write(data)
                    await process.stdin.drain()
                elif message.get("type") == "resize":
                    process.change_terminal_size(*dimensions(message))
                elif message.get("type") == "close":
                    return
        # stdout owns the shell lifetime; stderr EOF alone must not close an active PTY.
        tasks = [asyncio.create_task(output(process.stdout)), asyncio.create_task(input_())]
        stderr = asyncio.create_task(output(process.stderr))
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            for task in [*tasks, stderr]:
                task.cancel()
            await asyncio.gather(*tasks, stderr, return_exceptions=True)
            process.close()
