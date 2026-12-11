import asyncio
import os
import pty
import select
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from pydantic import ValidationError
from app.schemas import InteractiveExecRequest
from app.services import interactive_exec as service


class Reader:
    def __init__(self): self.queue = asyncio.Queue()
    async def read(self, n): return await self.queue.get()
    def feed(self, value): self.queue.put_nowait(value)

class Process:
    def __init__(self):
        self.stdout, self.stderr = Reader(), Reader()
        self.stderr.feed("")
        self.stdout.feed("Enter value: ")
        self.finished = asyncio.Event()
        self.exit_status = None
        self.inputs = []
        self.stdin = SimpleNamespace(write=self.write, drain=AsyncMock())
        self.closed = False
    def write(self, data):
        self.inputs.append(data)
        if data == "\x03": self.finish(130)
        elif data.endswith("\n"):
            self.stdout.feed("done\n")
            self.finish(0)
    def finish(self, status):
        if not self.finished.is_set():
            self.exit_status = status
            self.stdout.feed("")
            self.finished.set()
    async def wait(self, **kwargs): await self.finished.wait()
    def kill(self): self.finish(137)
    def close(self): self.closed = True
    def change_terminal_size(self, cols, rows): self.size = (cols, rows)

class Socket:
    def __init__(self): self.messages = []; self.inputs = asyncio.Queue(); self.ready = asyncio.Event()
    async def send_json(self, message):
        self.messages.append(message)
        if message["type"] == "ready": self.ready.set()
    async def receive_json(self): return await self.inputs.get()

class InteractiveTests(unittest.IsolatedAsyncioTestCase):
    async def setup_relay(self, timeout=1):
        process, socket = Process(), Socket()
        connection = SimpleNamespace(create_process=AsyncMock(return_value=process))
        task = asyncio.create_task(service.relay(socket, connection, SimpleNamespace(command="read value", timeout_seconds=timeout), 110, 28))
        await socket.ready.wait()
        return task, process, socket, connection

    async def test_streaming_and_input_use_pty_bash_without_waiting_for_final_result(self):
        task, process, socket, connection = await self.setup_relay()
        await asyncio.sleep(0.01)
        self.assertFalse(task.done(), "stderr EOF must not terminate the command")
        self.assertTrue(any(m.get("data") == "Enter value: " for m in socket.messages))
        await socket.inputs.put({"type": "input", "data": "answer\n"})
        result = await task
        self.assertEqual(result["exit_status"], 0)
        self.assertEqual(process.inputs, ["answer\n"])
        self.assertEqual(connection.create_process.call_args.kwargs["term_type"], "xterm-256color")
        self.assertIn("exec bash -c", connection.create_process.call_args.args[0])
        self.assertTrue(process.closed)

    async def test_cancel_requests_interrupt_and_cleans_up(self):
        task, process, socket, _ = await self.setup_relay()
        await socket.inputs.put({"type": "cancel"})
        result = await task
        self.assertTrue(result["interrupted"])
        self.assertIn("\x03", process.inputs)
        self.assertTrue(process.closed)

    async def test_total_timeout_cleans_up_and_does_not_replay(self):
        task, process, _, connection = await self.setup_relay(0.02)
        result = await task
        self.assertTrue(result["timed_out"])
        self.assertIsNone(result["exit_status"])
        connection.create_process.assert_awaited_once()

    async def test_oversized_input_is_rejected(self):
        task, process, socket, _ = await self.setup_relay()
        await socket.inputs.put({"type": "input", "data": "x" * 16385})
        with self.assertRaises(ValueError): await task
        self.assertTrue(process.closed)

    def test_schema_rejects_empty_long_commands_and_invalid_deadlines(self):
        for args in [{"command": ""}, {"command": "x"*8001}, {"command": "true", "timeout_seconds": 1201}]:
            with self.assertRaises(ValidationError): InteractiveExecRequest(**args)

    def test_real_local_pty_supports_dev_tty_read_and_process_substitution(self):
        # Harmless local PTY, no AWS targets or network installation involved.
        command = "read -r -p 'Question: ' answer </dev/tty; printf 'ANSWER=%s\n' \"$answer\"; cat <(printf 'BASH_OK')"
        pid, fd = pty.fork()
        if pid == 0:
            os.execv("/bin/bash", ["bash", "-c", service.shell_command(command)])
        output, sent = b"", False
        try:
            for _ in range(100):
                if select.select([fd], [], [], 0.05)[0]:
                    try: chunk = os.read(fd, 4096)
                    except OSError: break
                    if not chunk: break
                    output += chunk
                    if b"Question: " in output and not sent:
                        os.write(fd, b"local-test\n"); sent = True
                if b"BASH_OK" in output: break
            self.assertIn(b"ANSWER=local-test", output)
            self.assertIn(b"BASH_OK", output)
        finally:
            import signal
            try: os.kill(pid, signal.SIGTERM)
            except ProcessLookupError: pass
            os.waitpid(pid, 0)
            os.close(fd)


class InteractiveRouteTests(unittest.TestCase):
    def setUp(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from unittest.mock import patch
        from app.routers import terminal
        self.route = terminal
        terminal._command_sessions.clear()
        terminal._exec_running.clear()
        app = FastAPI(); app.include_router(terminal.router, prefix="/api")
        self.client = TestClient(app)
        self.url = "/api/instances/r/n/interactive-exec?credential_id=2"
        self.auth = {"type": "auth", "token": "test-token", "command": "read value", "timeout_seconds": 30}
        patches = [
            patch.object(terminal, "SessionLocal", return_value=MagicMock()),
            patch.object(terminal, "get_current_user", return_value=SimpleNamespace(id=1, is_admin=True)),
            patch.object(terminal, "_keys", return_value=("ak", "sk", SimpleNamespace(id=2))),
            patch.object(terminal, "_audit_interactive"),
        ]
        for item in patches: item.start(); self.addCleanup(item.stop)

    def test_bad_origin_and_nonadmin_cannot_resolve_target(self):
        from unittest.mock import patch
        from fastapi import HTTPException
        from starlette.websockets import WebSocketDisconnect
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect(self.url, headers={"origin": "http://evil.example"}): pass
        with patch.object(self.route, "get_current_admin", side_effect=HTTPException(403, "管理员权限")), patch.object(self.route, "target", new_callable=AsyncMock) as target:
            with self.client.websocket_connect(self.url, headers={"origin": "http://testserver"}) as ws:
                ws.send_json(self.auth); self.assertEqual(ws.receive_json()["type"], "error")
            target.assert_not_called()

    def test_unowned_credential_and_active_command_are_rejected(self):
        from unittest.mock import patch
        from fastapi import HTTPException
        with patch.object(self.route, "_keys", side_effect=HTTPException(404, "凭证不存在")), patch.object(self.route, "target", new_callable=AsyncMock) as target:
            with self.client.websocket_connect(self.url, headers={"origin": "http://testserver"}) as ws:
                ws.send_json(self.auth); self.assertEqual(ws.receive_json()["type"], "error")
            target.assert_not_called()
        self.route._exec_running.add((1,2,"r","n"))
        with self.client.websocket_connect(self.url, headers={"origin": "http://testserver"}) as ws:
            ws.send_json(self.auth); self.assertIn("已有命令", ws.receive_json()["message"])
        self.assertIn((1,2,"r","n"), self.route._exec_running)
        self.route._exec_running.clear()

    def test_valid_streamed_session_finishes_and_releases_its_slot(self):
        from unittest.mock import patch
        conn = MagicMock(); conn.wait_closed = AsyncMock()
        async def relay(ws, *_args, **_kwargs):
            await ws.send_json({"type":"ready"})
            await ws.send_json({"type":"output","data":"Question? "})
            self.assertEqual((await ws.receive_json())["data"], "hello\n")
            return {"exit_status":0,"timed_out":False,"interrupted":False}
        with patch.object(self.route, "target", new_callable=AsyncMock, return_value=("192.0.2.1","pw",None)), patch.object(self.route.ssh_terminal, "connect", new_callable=AsyncMock, return_value=(conn,"root")), patch.object(self.route.interactive_exec, "relay", side_effect=relay):
            with self.client.websocket_connect(self.url, headers={"origin":"http://testserver"}) as ws:
                ws.send_json(self.auth)
                self.assertEqual(ws.receive_json()["type"],"ready")
                self.assertEqual(ws.receive_json()["type"],"output")
                ws.send_json({"type":"input","data":"hello\n"})
                self.assertEqual(ws.receive_json()["exit_status"],0)
        self.assertEqual(self.route._command_sessions,{})
        self.assertEqual(self.route._exec_running,set())
        conn.close.assert_called_once()

    def test_cancel_during_setup_never_starts_remote_command(self):
        from unittest.mock import patch
        conn = MagicMock(); conn.wait_closed = AsyncMock()
        with patch.object(self.route, "target", new_callable=AsyncMock, return_value=("192.0.2.1","pw",None)), patch.object(self.route.ssh_terminal, "connect", new_callable=AsyncMock, return_value=(conn,"root")), patch.object(self.route.interactive_exec, "relay", new_callable=AsyncMock) as relay:
            with self.client.websocket_connect(self.url, headers={"origin":"http://testserver"}) as ws:
                ws.send_json(self.auth); ws.send_json({"type":"cancel"})
                self.assertTrue(ws.receive_json()["interrupted"])
            relay.assert_not_called()


class RealSshInteractiveTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_ssh_pty_stream_and_answer(self):
        import asyncssh
        seen = []
        async def handle(process):
            seen.append((process.command,process.term_type,process.term_size[:2]))
            process.stdout.write("Question? ")
            answer = await process.stdin.readline()
            process.stdout.write("answer="+answer)
            process.exit(0)
        class Server(asyncssh.SSHServer):
            def begin_auth(self,username): return False
        server=await asyncssh.listen("127.0.0.1",0,server_factory=Server,server_host_keys=[asyncssh.generate_private_key("ssh-ed25519")],process_factory=handle)
        conn=await asyncssh.connect("127.0.0.1",port=server.sockets[0].getsockname()[1],username="root",known_hosts=None)
        socket=Socket()
        await socket.inputs.put({"type":"input","data":"hello\n"})
        try:
            result=await service.relay(socket,conn,InteractiveExecRequest(command="read value",timeout_seconds=10),110,28)
            self.assertEqual(result["exit_status"],0)
            self.assertEqual(seen[0][1:],("xterm-256color",(110,28)))
            self.assertIn("answer=hello", "".join(m.get("data","") for m in socket.messages))
        finally:
            conn.close();await conn.wait_closed();server.close();await server.wait_closed()
