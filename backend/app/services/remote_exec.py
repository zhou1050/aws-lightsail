from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field

import asyncssh

MAX_OUTPUT_BYTES = 64 * 1024
CONNECT_TIMEOUT_SECONDS = 10


class RemoteExecError(Exception):
    """连接或登录阶段失败；命令本身的失败不算异常，走 RemoteExecResult。"""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass
class _Capture:
    data: bytearray = field(default_factory=bytearray)
    truncated: bool = False


@dataclass
class RemoteExecResult:
    exit_status: int | None
    stdout: str
    stderr: str
    truncated: bool
    timed_out: bool
    duration_ms: int


async def _drain(reader, capture: _Capture) -> None:
    # 超出上限后继续读并丢弃，否则远端写满通道窗口会卡住命令。
    while True:
        chunk = await reader.read(4096)
        if not chunk:
            return
        room = MAX_OUTPUT_BYTES - len(capture.data)
        if room > 0:
            capture.data += chunk[:room]
        if len(chunk) > max(room, 0):
            capture.truncated = True


def _decode(data: bytes | bytearray) -> str:
    return bytes(data).decode("utf-8", errors="replace")


async def run_command(
    host: str,
    password: str,
    command: str,
    *,
    timeout: float,
    port: int = 22,
    username: str = "root",
) -> RemoteExecResult:
    started = time.monotonic()
    try:
        conn = await asyncio.wait_for(
            asyncssh.connect(
                host,
                port=port,
                username=username,
                password=password,
                known_hosts=None,
                client_keys=None,
                agent_path=None,
                connect_timeout=CONNECT_TIMEOUT_SECONDS,
                login_timeout=CONNECT_TIMEOUT_SECONDS,
            ),
            CONNECT_TIMEOUT_SECONDS + 5,
        )
    except asyncssh.PermissionDenied as exc:
        raise RemoteExecError("SSH 登录失败：密码错误，或该实例未开启 root 密码登录") from exc
    except asyncio.TimeoutError as exc:
        raise RemoteExecError(f"连接 {host}:{port} 超时，请检查实例是否运行、防火墙是否放行 22 端口") from exc
    except (OSError, asyncssh.Error) as exc:
        raise RemoteExecError(f"无法连接 {host}:{port}：{exc}") from exc

    out, err = _Capture(), _Capture()
    timed_out = False
    async with conn:
        process = await conn.create_process(command, encoding=None)
        try:
            await asyncio.wait_for(
                asyncio.gather(
                    _drain(process.stdout, out),
                    _drain(process.stderr, err),
                    process.wait(check=False),
                ),
                timeout,
            )
        except asyncio.TimeoutError:
            timed_out = True
            try:
                process.kill()
            except (asyncssh.Error, OSError):
                pass
        exit_status = None if timed_out else process.exit_status

    return RemoteExecResult(
        exit_status=exit_status,
        stdout=_decode(out.data),
        stderr=_decode(err.data),
        truncated=out.truncated or err.truncated,
        timed_out=timed_out,
        duration_ms=int((time.monotonic() - started) * 1000),
    )
