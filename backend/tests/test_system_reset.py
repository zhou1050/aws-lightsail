import inspect
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException
from pydantic import ValidationError

from app.deps import get_current_admin
from app.routers import instances
from app.schemas import InstanceResetRequest
from app.services import system_reset as service
from app.services import lightsail as ls
from app.security import decrypt_secret

OLD_IP = {"attachedTo": "old", "isAttached": True, "ipAddress": "203.0.113.10"}
FREE_IP = {"isAttached": False, "ipAddress": "203.0.113.10"}
NEW_IP = {**OLD_IP, "attachedTo": "new"}


class SystemResetServiceTests(unittest.TestCase):
    def test_catalog_platform_comes_from_aws_and_bundle_must_support_it(self):
        with patch.object(ls, "get_blueprints", return_value=[
            {"blueprint_id": "debian_12", "type": "os", "platform": "LINUX_UNIX", "is_active": True}
        ]), patch.object(ls, "get_bundles", return_value=[
            {"bundle_id": "nano", "supported_platforms": ["LINUX_UNIX"], "is_active": True}
        ]):
            self.assertEqual(service.validate_target("ak", "sk", "region", "debian_12", "nano"), "LINUX_UNIX")
            with self.assertRaises(ls.LightsailError):
                service.validate_target("ak", "sk", "region", "windows", "nano")

    def test_app_blueprint_and_incompatible_bundle_rejected(self):
        with patch.object(ls, "get_blueprints", return_value=[
            {"blueprint_id": "wp", "type": "app", "platform": "LINUX_UNIX", "is_active": True},
            {"blueprint_id": "win", "type": "os", "platform": "WINDOWS", "is_active": True}
        ]), patch.object(ls, "get_bundles", return_value=[
            {"bundle_id": "nano", "supported_platforms": ["LINUX_UNIX"], "is_active": True}
        ]):
            for bp in ["wp", "win"]:
                with self.assertRaises(ls.LightsailError):
                    service.validate_target("ak", "sk", "region", bp, "nano")

    @patch.object(service.time, "sleep")
    def test_static_ip_transfer_reads_back_detach_and_attach(self, sleep):
        client = MagicMock()
        client.get_static_ip.side_effect = [{"staticIp": x} for x in [OLD_IP, FREE_IP, NEW_IP]]
        with patch.object(ls, "make_client", return_value=client):
            service.move_static_ip("ak", "sk", "region", "sip", "old", "new", "203.0.113.10")
        client.detach_static_ip.assert_called_once_with(staticIpName="sip")
        client.attach_static_ip.assert_called_once_with(staticIpName="sip", instanceName="new")
        client.delete_instance.assert_not_called()
        client.stop_instance.assert_not_called()
        client.release_static_ip.assert_not_called()

    @patch.object(service.time, "sleep")
    def test_attach_timeout_reconciles_success_without_rollback(self, sleep):
        client = MagicMock()
        client.get_static_ip.side_effect = [{"staticIp": x} for x in [OLD_IP, FREE_IP, NEW_IP]]
        client.attach_static_ip.side_effect = TimeoutError("unknown")
        with patch.object(ls, "make_client", return_value=client):
            service.move_static_ip("ak", "sk", "region", "sip", "old", "new", "203.0.113.10")
        client.attach_static_ip.assert_called_once()

    @patch.object(service.time, "sleep")
    def test_failed_transfer_restores_old_attachment_and_verifies_it(self, sleep):
        client = MagicMock()
        client.get_static_ip.side_effect = [{"staticIp": x} for x in [OLD_IP, FREE_IP, FREE_IP, OLD_IP]]
        client.attach_static_ip.side_effect = [RuntimeError("attach failed"), {}]
        with patch.object(ls, "make_client", return_value=client):
            with self.assertRaises(ls.LightsailError) as caught:
                service.move_static_ip("ak", "sk", "region", "sip", "old", "new", "203.0.113.10")
        self.assertEqual(caught.exception.code, "ResetIpRestored")
        self.assertEqual(client.attach_static_ip.call_args.kwargs["instanceName"], "old")

    def test_changed_source_ip_never_detaches(self):
        client = MagicMock()
        client.get_static_ip.return_value = {"staticIp": {**OLD_IP, "attachedTo": "other"}}
        with patch.object(ls, "make_client", return_value=client):
            with self.assertRaises(ls.LightsailError):
                service.move_static_ip("ak", "sk", "region", "sip", "old", "new", "203.0.113.10")
        client.detach_static_ip.assert_not_called()

    def test_initial_ip_read_failure_is_partial_and_never_detaches(self):
        client = MagicMock()
        client.get_static_ip.side_effect = TimeoutError("read failed")
        with patch.object(ls, "make_client", return_value=client):
            with self.assertRaises(ls.LightsailError):
                service.move_static_ip("ak", "sk", "region", "sip", "old", "new", "203.0.113.10")
        client.detach_static_ip.assert_not_called()
        client.attach_static_ip.assert_not_called()

    @patch.object(service.time, "sleep")
    def test_failed_rollback_reports_unknown_and_keeps_both_instances(self, sleep):
        client = MagicMock()
        client.get_static_ip.side_effect = [{"staticIp": x} for x in [OLD_IP, FREE_IP, FREE_IP]]
        client.attach_static_ip.side_effect = RuntimeError("failed")
        with patch.object(ls, "make_client", return_value=client):
            with self.assertRaises(ls.LightsailError) as caught:
                service.move_static_ip("ak", "sk", "region", "sip", "old", "new", "203.0.113.10")
        self.assertEqual(caught.exception.code, "ResetIpUnknown")
        client.delete_instance.assert_not_called()

    def test_freebsd_is_not_offered_as_password_compatible_linux(self):
        with self.assertRaises(ls.LightsailError):
            service.validate_target("ak", "sk", "region", "freebsd_15", "nano")

    def test_bad_passwords_rejected_by_schema(self):
        for password in ["short", " space-start", "ends-space ", "control\nchar"]:
            with self.assertRaises(ValidationError):
                InstanceResetRequest(new_instance_name="new", blueprint_id="debian", bundle_id="nano", password=password)


class SystemResetRouteTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = MagicMock()
        self.user = SimpleNamespace(id=1, is_admin=True, auto_stop_on_limit_default=False)
        self.old = {"name": "old", "state": "running", "static_ip_name": "sip", "public_ip": "203.0.113.10"}
        self.new = {"name": "new", "state": "running", "public_ip": "203.0.113.20"}
        self.patches = []
        def mock(target, name, **kwargs):
            p = patch.object(target, name, **kwargs)
            self.patches.append(p)
            return p.start()
        self.keys = mock(instances, "_keys", return_value=("ak", "sk", SimpleNamespace(id=2)))
        mock(instances, "_reject_external_aws_operation")
        self.settings = mock(instances, "get_setting", return_value=None)
        self.get = mock(ls, "get_instance", side_effect=[self.old, self.new])
        self.validate = mock(service, "validate_target", return_value="LINUX_UNIX")
        self.missing = mock(ls, "assert_instance_missing")
        self.create = mock(ls, "create_instance", return_value={"firewall_ok": True})
        self.move = mock(service, "move_static_ip")
        self.log = mock(instances, "_log")
        self.drop = mock(instances.instance_cache, "drop")
        self.lock = MagicMock()
        self.lock.acquire.return_value = True
        mock(instances, "instance_operation_lock", return_value=self.lock)
        self.addCleanup(lambda: [p.stop() for p in reversed(self.patches)])

    async def run_reset(self, **overrides):
        body = InstanceResetRequest(**{
            "new_instance_name": "new", "blueprint_id": "debian_12", "bundle_id": "nano",
            "password": "New-test-password", "confirm_reset": True, **overrides,
        })
        return await instances.reset_system("ap-east-1", "old", body, credential_id=2, user=self.user, db=self.db)

    async def test_new_clean_system_does_not_use_old_or_global_scripts(self):
        result = await self.run_reset()
        self.assertTrue(result["complete"])
        self.assertEqual(self.create.call_args.args[-4:], ("LINUX_UNIX", True, None, "once"))
        self.assertFalse(self.create.call_args.args[7])
        saved = self.db.add.call_args.args[0]
        self.assertEqual(decrypt_secret(saved.root_password_enc), "New-test-password")
        self.assertFalse(saved.monitor_enabled)
        self.assertFalse(saved.auto_change_ip)
        self.assertIsNone(saved.xiaov2board_node_id)
        self.move.assert_not_called()
        self.assertEqual(self.lock.release.call_count, 2)

    async def test_keep_ip_migrates_only_after_password_is_saved(self):
        self.move.side_effect = lambda *args: self.assertGreater(self.db.commit.call_count, 0)
        result = await self.run_reset(keep_static_ip=True)
        self.assertTrue(result["complete"])
        self.move.assert_called_once_with("ak", "sk", "ap-east-1", "sip", "old", "new", "203.0.113.10")

    async def test_missing_confirmation_creates_nothing(self):
        with self.assertRaises(HTTPException):
            await self.run_reset(confirm_reset=False)
        self.keys.assert_not_called()
        self.create.assert_not_called()

    async def test_same_name_rejected(self):
        with self.assertRaises(HTTPException):
            await self.run_reset(new_instance_name="old")
        self.create.assert_not_called()

    async def test_no_static_ip_rejected_before_create(self):
        self.old["static_ip_name"] = None
        with self.assertRaises(HTTPException):
            await self.run_reset(keep_static_ip=True)
        self.create.assert_not_called()

    async def test_linked_source_cannot_move_static_ip(self):
        self.settings.return_value = SimpleNamespace(xiaov2board_node_id=12)
        with self.assertRaises(HTTPException):
            await self.run_reset(keep_static_ip=True)
        self.create.assert_not_called()
        self.move.assert_not_called()

    async def test_existing_target_blocks_creation(self):
        self.missing.side_effect = ls.LightsailError("exists", code="InstanceAlreadyExists")
        with self.assertRaises(HTTPException):
            await self.run_reset()
        self.create.assert_not_called()
        self.move.assert_not_called()

    async def test_firewall_failure_keeps_original_ip_and_returns_new_instance(self):
        self.create.return_value = {"firewall_ok": False}
        result = await self.run_reset(keep_static_ip=True)
        self.assertFalse(result["complete"])
        self.assertTrue(result["created"])
        self.move.assert_not_called()
        self.assertGreater(self.db.commit.call_count, 0)

    async def test_pending_target_keeps_original_ip(self):
        self.new["state"] = "pending"
        result = await self.run_reset(keep_static_ip=True)
        self.assertFalse(result["complete"])
        self.move.assert_not_called()

    async def test_transfer_failure_preserves_new_login_and_returns_partial_result(self):
        self.move.side_effect = ls.LightsailError("restored", code="ResetIpRestored")
        result = await self.run_reset(keep_static_ip=True)
        self.assertTrue(result["created"])
        self.assertFalse(result["complete"])
        self.assertIn("restored", result["message"])
        saved = self.db.add.call_args.args[0]
        self.assertEqual(decrypt_secret(saved.root_password_enc), "New-test-password")

    async def test_owned_credential_error_cannot_create(self):
        self.keys.side_effect = HTTPException(status_code=404, detail="credential missing")
        with self.assertRaises(HTTPException):
            await self.run_reset()
        self.create.assert_not_called()

    async def test_windows_uses_selected_platform_for_password_initialization(self):
        self.validate.return_value = "WINDOWS"
        result = await self.run_reset(blueprint_id="windows_server_2022", password="New-Win-pass123!")
        self.assertTrue(result["complete"])
        self.assertEqual(self.create.call_args.args[9], "WINDOWS")
        self.assertEqual(self.create.call_args.args[8], "New-Win-pass123!")

    async def test_weak_windows_password_fails_before_creation(self):
        self.validate.return_value = "WINDOWS"
        with self.assertRaises(HTTPException) as caught:
            await self.run_reset(blueprint_id="windows_server_2022", password="lowercaseonly")
        self.assertEqual(caught.exception.status_code, 422)
        self.create.assert_not_called()

    def test_reset_is_admin_only(self):
        self.assertIs(inspect.signature(instances.reset_system).parameters["user"].default.dependency, get_current_admin)
