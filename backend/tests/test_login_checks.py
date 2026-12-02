import inspect
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException
from sqlalchemy import create_engine, inspect as db_inspect
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.deps import get_current_admin
from app.models import User, AwsCredential, InstanceSetting, InstanceLoginCheck
from app.routers import instances
from app.schemas import InstanceLoginTest
from app.security import encrypt_secret
from app.services import login_checks, instance_maintenance as service


class LoginProbeTest(unittest.IsolatedAsyncioTestCase):
    async def test_authentication_success_runs_no_commands(self):
        conn = MagicMock()
        conn.__aenter__ = AsyncMock(return_value=conn)
        conn.__aexit__ = AsyncMock()
        with patch.object(service.asyncssh, "connect", new=AsyncMock(return_value=conn)) as connect:
            status, _ = await service.test_login("192.0.2.1", "password")
        self.assertEqual(status, "healthy")
        conn.run.assert_not_called()
        self.assertEqual(connect.call_args.kwargs["username"], "root")
        self.assertEqual(connect.call_args.kwargs["password"], "password")

    async def test_errors_have_distinct_sanitized_reasons(self):
        for error, expected in [
            (service.asyncssh.PermissionDenied("secret should not escape"), "密码认证失败"),
            (TimeoutError("secret should not escape"), "SSH 登录超时"),
            (ConnectionRefusedError("secret should not escape"), "拒绝连接"),
            (OSError("secret should not escape"), "SSH 连接失败"),
        ]:
            with patch.object(service.asyncssh, "connect", new=AsyncMock(side_effect=error)):
                status, message = await service.test_login("192.0.2.1", "password")
            self.assertEqual(status, "abnormal")
            self.assertIn(expected, message)
            self.assertNotIn("secret", message)


class LoginCheckRouteTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.user = User(id=1, username="admin", password_hash="hash", is_admin=True)
        self.db.add(self.user)
        for cid in [2, 3]:
            self.db.add(AwsCredential(id=cid, user_id=1, access_key_id_enc="enc", secret_access_key_enc="enc"))
        self.setting = InstanceSetting(
            user_id=1, credential_id=2, region="region", instance_name="server",
            root_password_enc=encrypt_secret("Saved-pass123"),
        )
        self.db.add(self.setting)
        self.db.commit()
        self.raw = {"region": "region", "name": "server", "state": "running", "public_ip": "192.0.2.1",
                    "blueprint_id": "debian_12", "created_at": datetime(2026, 12, 2, tzinfo=timezone.utc)}
        self.lock = MagicMock()
        self.lock.acquire.return_value = True
        self.patches = []
        def mock(target, name, **kwargs):
            p = patch.object(target, name, **kwargs)
            self.patches.append(p)
            return p.start()
        self.keys = mock(instances, "_keys", return_value=("ak", "sk", self.db.get(AwsCredential, 2)))
        self.get = mock(instances.ls, "get_instance", return_value=self.raw)
        mock(instances, "instance_operation_lock", return_value=self.lock)
        self.probe = mock(service, "test_login", new=AsyncMock(return_value=("healthy", "login passed")))
        self.change = mock(service, "change_password", new=AsyncMock())
        self.addCleanup(lambda: [p.stop() for p in reversed(self.patches)])
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.db.close)

    async def run_check(self, password=None):
        return await instances.test_instance_login(
            "region", "server", InstanceLoginTest(password=password),
            credential_id=2, user=self.user, db=self.db)

    async def test_saved_password_is_tested_without_changing_it(self):
        before = self.setting.root_password_enc
        result = await self.run_check()
        self.probe.assert_awaited_once_with("192.0.2.1", "Saved-pass123")
        self.assertEqual(self.setting.root_password_enc, before)
        self.assertEqual(result["login_status"], "healthy")
        self.change.assert_not_called()
        self.assertNotIn("Saved-pass123", str(result))
        self.assertNotIn("Saved-pass123", str(self.db.query(instances.OperationLog).first().message))

    async def test_failure_persists_and_success_clears_same_record(self):
        self.probe.return_value = ("abnormal", "authentication failed")
        await self.run_check()
        self.db.expire_all()
        saved = login_checks.fields(self.db, 1, 2, self.raw, self.setting)
        self.assertEqual(saved["login_status"], "abnormal")
        self.assertEqual(saved["login_checked_at"].utcoffset().total_seconds(), 0)
        self.probe.return_value = ("healthy", "login passed")
        await self.run_check()
        self.assertEqual(self.db.query(InstanceLoginCheck).count(), 1)
        self.assertEqual(login_checks.fields(self.db, 1, 2, self.raw, self.setting)["login_status"], "healthy")

    async def test_common_password_does_not_replace_saved_password(self):
        before = self.setting.root_password_enc
        await self.run_check("Different-password")
        self.probe.assert_awaited_once_with("192.0.2.1", "Different-password")
        self.assertEqual(self.setting.root_password_enc, before)

    async def test_missing_saved_password_is_unavailable_without_connection(self):
        self.setting.root_password_enc = None
        result = await self.run_check()
        self.assertEqual(result["login_status"], "unavailable")
        self.probe.assert_not_called()

    async def test_corrupt_password_is_unavailable_not_authentication_failure(self):
        self.setting.root_password_enc = "bad-ciphertext"
        result = await self.run_check()
        self.assertEqual(result["login_status"], "unavailable")
        self.probe.assert_not_called()

    async def test_unsupported_or_stopped_is_not_marked_login_abnormal(self):
        for change in [{"state": "stopped"}, {"public_ip": None}, {"blueprint_id": "windows_server_2022"}, {"blueprint_id": "freebsd_15"}]:
            original = self.raw.copy()
            self.raw.update(change)
            result = await self.run_check()
            self.assertEqual(result["login_status"], "unavailable")
            self.raw.update(original)
        self.probe.assert_not_called()

    async def test_result_scope_isolated_by_credential_user_and_region(self):
        await self.run_check()
        self.assertEqual(login_checks.fields(self.db, 1, 3, self.raw, self.setting), {})
        self.assertEqual(login_checks.fields(self.db, 2, 2, self.raw, self.setting), {})
        self.assertEqual(login_checks.fields(self.db, 1, 2, {**self.raw, "region": "other"}, self.setting), {})

    async def test_ip_password_state_or_instance_identity_changes_make_result_stale(self):
        await self.run_check()
        for raw in [
            {**self.raw, "public_ip": "192.0.2.2"}, {**self.raw, "state": "stopped"},
            {**self.raw, "blueprint_id": "ubuntu_24"}, {**self.raw, "created_at": datetime.now(timezone.utc)},
        ]:
            self.assertEqual(login_checks.fields(self.db, 1, 2, raw, self.setting)["login_status"], "stale")
        self.setting.root_password_enc = encrypt_secret("another-password")
        self.assertEqual(login_checks.fields(self.db, 1, 2, self.raw, self.setting)["login_status"], "stale")

    async def test_list_output_keeps_aws_state_and_monitor_state_independent(self):
        self.probe.return_value = ("abnormal", "authentication failed")
        await self.run_check()
        with patch.object(instances, "traffic_for_instance", return_value={}), patch.object(instances, "_startup_script_fields", return_value={}):
            output = instances._to_out(self.db, self.user, self.raw, 2, "su")
        self.assertEqual(output.login_status, "abnormal")
        self.assertEqual(output.state, "running")
        self.assertEqual(output.monitor_status, "disabled")

    async def test_no_credential_access_prevents_login(self):
        self.keys.side_effect = HTTPException(status_code=404, detail="not owned")
        with self.assertRaises(HTTPException):
            await self.run_check()
        self.probe.assert_not_called()
        self.assertEqual(self.db.query(InstanceLoginCheck).count(), 0)

    async def test_busy_instance_does_not_overwrite_previous_result(self):
        await self.run_check()
        self.lock.acquire.return_value = False
        with self.assertRaises(HTTPException):
            await self.run_check()
        self.assertEqual(self.db.query(InstanceLoginCheck).first().status, "healthy")

    def test_admin_only(self):
        self.assertIs(inspect.signature(instances.test_instance_login).parameters["user"].default.dependency, get_current_admin)

    def test_existing_database_can_add_table_idempotently_without_touching_instances(self):
        InstanceLoginCheck.__table__.drop(self.engine)
        Base.metadata.create_all(self.engine)
        Base.metadata.create_all(self.engine)
        self.assertIn("instance_login_checks", db_inspect(self.engine).get_table_names())
        self.assertEqual(self.db.query(User).count(), 1)
        self.assertEqual(self.db.query(InstanceSetting).count(), 1)
