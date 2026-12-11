"""Live, non-replayed command sessions. Inputs and outputs are never persisted."""
import asyncio
import shlex
from contextlib import suppress

from app.schemas import InteractiveExecRequest


def shell_command(command: str, *, as_root: bool = False) -> str:
    # An explicit Bash shell supports process substitution regardless of login shell.
    # Disable PTY echo so entered passwords/tokens are not echoed by the terminal.
    return "stty -echo; exec " + ("sudo -n " if as_root else "") + "bash -c " + shlex.quote(command)


async def relay(socket, connection, body: InteractiveExecRequest, cols: int, rows: int, *, as_root: bool = False) -> dict:
    process = await connection.create_process(
        shell_command(body.command, as_root=as_root), term_type="xterm-256color", term_size=(cols, rows),
        encoding="utf-8", errors="replace",
    )
    send_lock = asyncio.Lock()
    async def send(message):
        async with send_lock:
            await socket.send_json(message)
    async def output(reader):
        while True:
            chunk = await reader.read(4096)
            if not chunk:
                return
            await send({"type": "output", "data": chunk})
    async def input_():
        while True:
            message = await socket.receive_json()
            kind = message.get("type")
            if kind == "input":
                data = message.get("data")
                if not isinstance(data, str) or len(data) > 16384:
                    raise ValueError("单次输入最多 16384 字符")
                process.stdin.write(data)
                await process.stdin.drain()
            elif kind == "cancel":
                return
            elif kind == "resize":
                from app.services.ssh_terminal import dimensions
                process.change_terminal_size(*dimensions(message))
            else:
                raise ValueError("不支持的交互消息")
    async def interrupt():
        with suppress(Exception):
            process.stdin.write("\x03")
            await process.stdin.drain()
        try:
            await asyncio.wait_for(asyncio.shield(waiter), 2)
        except asyncio.TimeoutError:
            with suppress(Exception):
                process.kill()
    waiter = asyncio.create_task(process.wait(check=False))
    receiver = asyncio.create_task(input_())
    outputs = [asyncio.create_task(output(process.stdout)), asyncio.create_task(output(process.stderr))]
    interrupted = timed_out = False
    try:
        await send({"type": "ready"})
        deadline = asyncio.get_running_loop().time() + body.timeout_seconds
        done, _ = await asyncio.wait([waiter, receiver, *outputs], timeout=body.timeout_seconds, return_when=asyncio.FIRST_COMPLETED)
        # EOF on a stream is not command completion. Continue monitoring the process.
        while done and waiter not in done and receiver not in done:
            for task in done:
                task.result()
            pending_outputs = [task for task in outputs if not task.done()]
            done, _ = await asyncio.wait([waiter, receiver, *pending_outputs], timeout=max(0, deadline - asyncio.get_running_loop().time()), return_when=asyncio.FIRST_COMPLETED)
        if not done:
            timed_out = True
            await interrupt()
        elif receiver in done:
            receiver.result()
            interrupted = True
            await interrupt()
        else:
            waiter.result()
        with suppress(asyncio.TimeoutError):
            await asyncio.wait_for(asyncio.gather(*outputs), 2)
        return {"exit_status": None if timed_out else process.exit_status,
                "timed_out": timed_out, "interrupted": interrupted}
    finally:
        process.close()
        for task in [waiter, receiver, *outputs]:
            task.cancel()
        await asyncio.gather(waiter, receiver, *outputs, return_exceptions=True)
