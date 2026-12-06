import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch, AsyncMock

import asyncssh
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.routers import terminal
from app.services import ssh_terminal
from app.services.remote_exec import RemoteExecError


class TerminalRouteTest(unittest.TestCase):
    def setUp(self):
        self.db_patch = patch.object(terminal, "SessionLocal", return_value=MagicMock())
        self.db_patch.start(); self.addCleanup(self.db_patch.stop)
        terminal._active.clear()
        self.app = FastAPI()
        self.app.include_router(terminal.router, prefix="/api")
        self.client = TestClient(self.app)
        self.url = "/api/instances/r/n/terminal?credential_id=2"

    def test_bad_origin_cannot_connect(self):
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect(self.url, headers={"origin": "http://evil.example"}):
                pass

    def test_missing_auth_does_not_resolve_target(self):
        with patch.object(terminal, "target", new_callable=AsyncMock) as target:
            with self.client.websocket_connect(self.url, headers={"origin": "http://testserver"}) as ws:
                ws.send_json({"type": "auth"})
                self.assertEqual(ws.receive_json()["type"], "error")
            target.assert_not_awaited()

    def test_expired_token_and_nonadmin_are_rejected(self):
        for error in [HTTPException(401, "令牌无效或已过期"), HTTPException(403, "需要管理员权限")]:
            with self.subTest(code=error.status_code), patch.object(terminal, "get_current_user", side_effect=error), patch.object(terminal, "target", new_callable=AsyncMock) as target:
                with self.client.websocket_connect(self.url, headers={"origin": "http://testserver"}) as ws:
                    ws.send_json({"type": "auth", "token": "test-token"})
                    self.assertEqual(ws.receive_json()["message"], error.detail)
                target.assert_not_awaited()

    def test_session_limits_reject_before_connect(self):
        terminal._active.update({str(i): 1 for i in range(3)})
        with patch.object(terminal, "get_current_user", return_value=SimpleNamespace(id=1, is_admin=True)), patch.object(terminal, "target", new_callable=AsyncMock) as target:
            with self.client.websocket_connect(self.url, headers={"origin": "http://testserver"}) as ws:
                ws.send_json({"type": "auth", "token": "test-token"})
                self.assertIn("上限", ws.receive_json()["message"])
            target.assert_not_awaited()
        self.assertEqual(len(terminal._active), 3)

    def test_success_and_disconnect_release_connection_and_slot(self):
        conn = MagicMock(); conn.wait_closed = AsyncMock()
        async def relay(ws, *_args):
            await ws.send_json({"type": "output", "data": "hello 你好"})
            await ws.receive_json()
        with patch.object(terminal, "get_current_user", return_value=SimpleNamespace(id=1, is_admin=True)), patch.object(terminal, "target", new_callable=AsyncMock, return_value=("203.0.113.1", "secret", None)), patch.object(terminal.ssh_terminal, "connect", new_callable=AsyncMock, return_value=(conn, "root")), patch.object(terminal.ssh_terminal, "relay", side_effect=relay):
            with self.client.websocket_connect(self.url, headers={"origin": "http://testserver"}) as ws:
                ws.send_json({"type": "auth", "token": "test-token", "mode": "saved"})
                self.assertEqual(ws.receive_json(), {"type": "ready", "username": "root"})
                self.assertEqual(ws.receive_json()["data"], "hello 你好")
                ws.send_json({"type": "close"})
                self.assertEqual(ws.receive_json()["type"], "closed")
        conn.close.assert_called()
        self.assertEqual(terminal._active, {})


class TerminalTargetTest(unittest.IsolatedAsyncioTestCase):
    async def test_saved_password_and_aws_modes_resolve_from_own_credential(self):
        for mode in ["saved", "aws"]:
            with self.subTest(mode=mode), patch.object(terminal, "_reject_external_aws_operation"), patch.object(terminal, "_keys", return_value=("ak", "sk", SimpleNamespace(id=2))), patch.object(terminal.ls, "get_instance", return_value={"state": "running", "public_ip": "203.0.113.2", "blueprint_id": "debian_12"}), patch.object(terminal, "get_setting", return_value=SimpleNamespace(root_password_enc="encrypted")) as setting, patch.object(terminal, "decrypt_secret", return_value="pw"), patch.object(terminal.instance_maintenance, "temporary_access", return_value={"username": "debian"}) as access:
                result = await terminal.target(MagicMock(), SimpleNamespace(id=1), "r", "n", 2, mode)
                self.assertEqual(result[0], "203.0.113.2")
                if mode == "saved":
                    self.assertEqual(result[1:], ("pw", None))
                    self.assertEqual(setting.call_args.args[-1], 2)
                    access.assert_not_called()
                else:
                    self.assertEqual(result[1:], (None, {"username": "debian"}))
                    setting.assert_not_called()

    async def test_stopped_missing_ip_windows_and_missing_password_rejected(self):
        for raw in [{"state": "stopped"}, {"state": "running"}, {"state": "running", "public_ip": "203.0.113.1", "blueprint_id": "windows_server_2022"}, {"state": "running", "public_ip": "203.0.113.1", "blueprint_id": "debian_12"}]:
            with patch.object(terminal, "_reject_external_aws_operation"), patch.object(terminal, "_keys", return_value=("ak", "sk", SimpleNamespace(id=2))), patch.object(terminal.ls, "get_instance", return_value=raw), patch.object(terminal, "get_setting", return_value=None):
                with self.assertRaises(HTTPException):
                    await terminal.target(MagicMock(), SimpleNamespace(id=1), "r", "n", 2, "saved")


class TerminalBridgeTest(unittest.IsolatedAsyncioTestCase):
    async def test_real_ssh_pty_bidirectional_unicode_and_resize(self):
        sizes = []
        async def handle(process):
            sizes.append(process.term_size[:2])
            process.stdout.write("ready\n")
            while True:
                try:
                    text = await process.stdin.readline()
                    break
                except asyncssh.TerminalSizeChanged:
                    pass
            process.stdout.write("echo:" + text)
            process.exit(0)
        class Server(asyncssh.SSHServer):
            def begin_auth(self, username): return False
        server = await asyncssh.listen("127.0.0.1", 0, server_factory=Server, server_host_keys=[asyncssh.generate_private_key("ssh-ed25519")], process_factory=handle)
        conn = await asyncssh.connect("127.0.0.1", port=server.sockets[0].getsockname()[1], username="root", known_hosts=None)
        received = []
        queue = asyncio.Queue()
        await queue.put({"type": "resize", "cols": 80, "rows": 24})
        await queue.put({"type": "input", "data": "你好\n"})
        ws = SimpleNamespace(receive_json=queue.get)
        async def send(message): received.append(message)
        ws.send_json = send
        try:
            await asyncio.wait_for(ssh_terminal.relay(ws, conn, 100, 30), 5)
            self.assertEqual(sizes, [(100, 30)])
            self.assertIn("echo:你好", "".join(m["data"] for m in received))
        finally:
            conn.close(); await conn.wait_closed()
            server.close(); await server.wait_closed()

    def test_dimensions_reject_unbounded_or_noninteger_values(self):
        for data in [{"cols": 1}, {"rows": 1000}, {"cols": "80"}, {"rows": True}]:
            with self.assertRaises(ValueError): ssh_terminal.dimensions(data)
        self.assertEqual(ssh_terminal.dimensions({}), (100, 30))


class TemporaryCertificateTest(unittest.IsolatedAsyncioTestCase):
    async def test_pem_ec_key_without_public_component_connects_using_aws_style_certificate(self):
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.serialization import Encoding, PrivateFormat, PublicFormat, NoEncryption
        from app.services.temporary_ssh_keys import keypair
        private = ec.generate_private_key(ec.SECP256R1())
        pem = private.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode()
        public = asyncssh.import_public_key(private.public_key().public_bytes(Encoding.OpenSSH, PublicFormat.OpenSSH))
        ca = asyncssh.generate_private_key("ssh-ed25519")
        cert = ca.generate_user_certificate(public, "qa", principals=["admin"])
        access = {"privateKey": pem, "certKey": cert.export_certificate().decode(), "username": "admin"}
        key, imported = keypair(access)
        self.assertEqual(key.public_data, imported.key.public_data)
        class Server(asyncssh.SSHServer):
            def public_key_auth_supported(self): return True
            def validate_ca_key(self, username, key): return username == "admin" and key == ca.convert_to_public()
        server = await asyncssh.listen("127.0.0.1", 0, server_factory=Server, server_host_keys=[asyncssh.generate_private_key("ssh-ed25519")])
        try:
            conn = await asyncssh.connect("127.0.0.1", port=server.sockets[0].getsockname()[1], username="admin", client_keys=[keypair(access)], known_hosts=None)
            conn.close(); await conn.wait_closed()
        finally:
            server.close(); await server.wait_closed()
        other = ec.generate_private_key(ec.SECP256R1())
        access["privateKey"] = other.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode()
        with self.assertRaises(RemoteExecError): keypair(access)
