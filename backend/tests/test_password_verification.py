import inspect
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException
from pydantic import ValidationError

from app.deps import get_current_admin
from app.routers import instances
from app.schemas import InstancePasswordVerify
from app.security import decrypt_secret
from app.services import instance_maintenance as service


class VerifyPasswordServiceTest(unittest.IsolatedAsyncioTestCase):
    async def test_probe_only_connects_and_never_executes_commands(self):
        conn = MagicMock()
        conn.__aenter__ = AsyncMock(return_value=conn)
        conn.__aexit__ = AsyncMock()
        with patch.object(service.asyncssh, "connect", new=AsyncMock(return_value=conn)) as connect:
            self.assertTrue(await service.verify_password("192.0.2.1", "New-pass123"))
        conn.run.assert_not_called()
        self.assertEqual(connect.call_args.args, ("192.0.2.1",))
        self.assertEqual(connect.call_args.kwargs["password"], "New-pass123")
        self.assertEqual(connect.call_args.kwargs["username"], "root")

    async def test_failed_probe_reports_false_without_password_change(self):
        with patch.object(service.asyncssh, "connect", new=AsyncMock(side_effect=OSError("closed"))):
            self.assertFalse(await service.verify_password("192.0.2.1", "New-pass123"))


class VerifyPasswordRouteTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = MagicMock()
        self.lock = MagicMock()
        self.lock.acquire.return_value = True
        self.raw = {"state": "running", "public_ip": "192.0.2.1", "blueprint_id": "debian_12"}
        self.user = SimpleNamespace(id=1, auto_stop_on_limit_default=False)
        self.body = InstancePasswordVerify(new_password="New-pass123")
        self.patchers = []
        def mock(target, name, **kwargs):
            p = patch.object(target, name, **kwargs)
            self.patchers.append(p)
            return p.start()
        self.keys = mock(instances, "_keys", return_value=("ak", "sk", SimpleNamespace(id=2)))
        self.get = mock(instances.ls, "get_instance", return_value=self.raw)
        self.settings = mock(instances, "get_setting", return_value=None)
        mock(instances, "instance_operation_lock", return_value=self.lock)
        self.verify = mock(service, "verify_password", new=AsyncMock(return_value=True))
        self.change = mock(service, "change_password", new=AsyncMock())
        self.log = mock(instances, "_log")
        self.drop = mock(instances.instance_cache, "drop")
        self.addCleanup(lambda: [p.stop() for p in reversed(self.patchers)])

    async def run_route(self):
        return await instances.verify_login_password(
            "region", "server", self.body, credential_id=2, user=self.user, db=self.db)

    async def test_verified_password_is_encrypted_and_saved(self):
        result = await self.run_route()
        self.assertTrue(result.password_verified)
        saved = self.db.add.call_args.args[0]
        self.assertEqual(decrypt_secret(saved.root_password_enc), self.body.new_password)
        self.assertEqual(saved.credential_id, 2)
        self.change.assert_not_called()
        self.assertNotIn(self.body.new_password, str(self.log.call_args))
        self.lock.release.assert_called_once()

    async def test_failed_verification_never_overwrites_saved_password(self):
        self.verify.return_value = False
        setting = SimpleNamespace(root_password_enc="previous")
        self.settings.return_value = setting
        result = await self.run_route()
        self.assertFalse(result.password_verified)
        self.assertEqual(setting.root_password_enc, "previous")
        self.change.assert_not_called()
        self.drop.assert_not_called()

    async def test_confirmed_login_updates_existing_record(self):
        setting = SimpleNamespace(root_password_enc="previous")
        self.settings.return_value = setting
        await self.run_route()
        self.assertEqual(decrypt_secret(setting.root_password_enc), self.body.new_password)
        self.db.add.assert_not_called()

    async def test_wrong_credential_blocks_probe(self):
        self.keys.side_effect = HTTPException(status_code=404, detail="not owned")
        with self.assertRaises(HTTPException):
            await self.run_route()
        self.verify.assert_not_called()

    async def test_running_operation_blocks_probe(self):
        self.lock.acquire.return_value = False
        with self.assertRaises(HTTPException) as caught:
            await self.run_route()
        self.assertEqual(caught.exception.status_code, 409)
        self.verify.assert_not_called()

    async def test_stopped_or_no_ip_instance_cannot_be_probed(self):
        self.raw["state"] = "stopped"
        with self.assertRaises(HTTPException):
            await self.run_route()
        self.verify.assert_not_called()

    async def test_windows_or_freebsd_are_not_linux_probes(self):
        for blueprint in ["windows_server_2022", "freebsd_15"]:
            self.raw["blueprint_id"] = blueprint
            with self.assertRaises(HTTPException):
                await self.run_route()
        self.verify.assert_not_called()

    def test_route_requires_admin(self):
        self.assertIs(inspect.signature(instances.verify_login_password).parameters["user"].default.dependency, get_current_admin)

    def test_bad_probe_password_is_rejected(self):
        for password in ["short", " space-start", "ends-space ", "control\nchar"]:
            with self.assertRaises(ValidationError):
                InstancePasswordVerify(new_password=password)
