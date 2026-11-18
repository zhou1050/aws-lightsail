import inspect
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException
from app.deps import get_current_admin
from app.routers import instances
from app.schemas import InstancePasswordUpdate
from app.services import instance_maintenance as maintenance
from app.services import lightsail as ls
from app.services.remote_exec import RemoteExecError

ALL_PORTS = [{"protocol": "-1", "fromPort": 0, "toPort": 65535, "state": "open",
              "cidrs": ["0.0.0.0/0"], "ipv6Cidrs": ["::/0"]}]


class FirewallMaintenanceTest(unittest.TestCase):
    def test_all_protocols_and_both_ip_families_read_back(self):
        client = MagicMock()
        client.get_instance_port_states.return_value = {"portStates": ALL_PORTS}
        with patch.object(ls, "make_client", return_value=client), patch.object(ls, "_open_ports_with_retry", return_value=None):
            maintenance.open_ports("ak", "sk", "region", "name")

    def test_tcp_443_alone_is_not_full_port_verification(self):
        client = MagicMock()
        client.get_instance_port_states.return_value = {"portStates": [{"protocol": "tcp", "fromPort": 443, "toPort": 443}]}
        with patch.object(ls, "make_client", return_value=client), patch.object(ls, "_open_ports_with_retry", return_value=None):
            with self.assertRaises(ls.LightsailError):
                maintenance.open_ports("ak", "sk", "region", "name")

    def test_permission_error_hides_aws_response(self):
        with patch.object(ls, "make_client") as make:
            make.return_value.get_instance_access_details.side_effect = RuntimeError("secret-aws-response")
            with self.assertRaises(RemoteExecError) as error:
                maintenance.temporary_access("ak", "sk", "region", "name")
        self.assertNotIn("secret-aws-response", str(error.exception))


class FirewallSummaryTest(unittest.TestCase):
    def test_separate_ipv4_and_ipv6_rules_cover_both_families(self):
        ipv4 = {**ALL_PORTS[0], "ipv6Cidrs": []}
        ipv6 = {**ALL_PORTS[0], "cidrs": []}
        self.assertTrue(maintenance.summarize_ports([ipv4, ipv6])["all_open"])

    def test_only_ipv4_is_not_all_open(self):
        rule = {**ALL_PORTS[0], "ipv6Cidrs": []}
        result = maintenance.summarize_ports([rule])
        self.assertTrue(result["ipv4_all_open"])
        self.assertFalse(result["ipv6_all_open"])
        self.assertFalse(result["all_open"])

    def test_default_tcp_ports_and_restricted_cidrs_not_all_open(self):
        for rules in (
            [],
            [{"protocol": "tcp", "state": "open", "fromPort": 0, "toPort": 65535, "cidrs": ["0.0.0.0/0"], "ipv6Cidrs": ["::/0"]}],
            [{**ALL_PORTS[0], "state": "closed"}],
            [{**ALL_PORTS[0], "cidrs": ["192.0.2.0/24"]}],
        ):
            self.assertFalse(maintenance.summarize_ports(rules)["all_open"])

    def test_aws_read_failure_is_error_instead_of_closed_status(self):
        with patch.object(ls, "make_client") as make:
            make.return_value.get_instance_port_states.side_effect = RuntimeError("AWS read failed")
            with self.assertRaises(ls.LightsailError):
                maintenance.check_ports("ak", "sk", "region", "name")


class PasswordMaintenanceTest(unittest.IsolatedAsyncioTestCase):
    async def test_password_sent_on_stdin_and_nonzero_exit_fails(self):
        conn = MagicMock()
        conn.__aenter__ = AsyncMock(return_value=conn)
        conn.__aexit__ = AsyncMock()
        conn.run = AsyncMock(return_value=SimpleNamespace(exit_status=1))
        with patch.object(maintenance.asyncssh, "connect", new=AsyncMock(return_value=conn)):
            with self.assertRaises(RemoteExecError):
                await maintenance.change_password("host", "new-secret-123", current_password="old", access=None)
        args, kwargs = conn.run.call_args
        self.assertEqual(args, ("bash -s",))
        self.assertNotIn("new-secret-123", args[0])
        self.assertIn("chpasswd", kwargs["input"])

    async def test_new_password_login_verified_after_script_execution(self):
        conn = MagicMock()
        conn.__aenter__ = AsyncMock(return_value=conn)
        conn.__aexit__ = AsyncMock()
        conn.run = AsyncMock(return_value=SimpleNamespace(exit_status=0))
        with patch.object(maintenance.asyncssh, "connect", new=AsyncMock(return_value=conn)) as connect:
            verified = await maintenance.change_password("host", "new-secret-123", current_password="old", access=None)
        self.assertTrue(verified)
        self.assertEqual(connect.call_args.kwargs["password"], "new-secret-123")

    async def test_failed_login_verification_is_reported_after_change(self):
        conn = MagicMock()
        conn.__aenter__ = AsyncMock(return_value=conn)
        conn.__aexit__ = AsyncMock()
        conn.run = AsyncMock(return_value=SimpleNamespace(exit_status=0))
        with patch.object(maintenance.asyncssh, "connect", new=AsyncMock(side_effect=[conn, OSError("closed")])):
            verified = await maintenance.change_password("host", "new-secret-123", current_password="old", access=None)
        self.assertFalse(verified)

    async def test_missing_temporary_keys_fails_before_connection(self):
        with patch.object(maintenance.asyncssh, "connect") as connect:
            with self.assertRaises(RemoteExecError):
                await maintenance.change_password("host", "new-secret-123", current_password=None, access={})
            connect.assert_not_called()

    async def test_route_creates_missing_setting_after_remote_success(self):
        await self._route(success=True)

    async def test_route_does_not_store_password_on_remote_failure(self):
        await self._route(success=False)

    async def _route(self, success):
        user = SimpleNamespace(id=1, auto_stop_on_limit_default=False)
        db = MagicMock()
        lock = MagicMock()
        lock.acquire.return_value = True
        request = InstancePasswordUpdate(new_password="new-secret-123", use_temporary_key=True)
        remote = AsyncMock(return_value=True, side_effect=None if success else RemoteExecError("operation failed"))
        with (
            patch.object(instances, "_reject_external_aws_operation"),
            patch.object(instances, "_keys", return_value=("ak", "sk", SimpleNamespace(id=2))),
            patch.object(instances, "instance_operation_lock", return_value=lock),
            patch.object(instances.ls, "get_instance", return_value={"state": "running", "public_ip": "192.0.2.1", "blueprint_id": "debian_12"}),
            patch.object(instances, "get_setting", return_value=None),
            patch.object(instances.instance_maintenance, "temporary_access", return_value={"username": "admin"}),
            patch.object(instances.instance_maintenance, "change_password", remote),
            patch.object(instances, "encrypt_secret", return_value="encrypted"),
            patch.object(instances, "_log") as log,
            patch.object(instances.instance_cache, "drop"),
        ):
            if success:
                await instances.update_login_password("region", "name", request, user=user, db=db, credential_id=2)
                setting = db.add.call_args.args[0]
                self.assertEqual(setting.root_password_enc, "encrypted")
            else:
                with self.assertRaises(HTTPException):
                    await instances.update_login_password("region", "name", request, user=user, db=db, credential_id=2)
                db.add.assert_not_called()
            self.assertNotIn(request.new_password, str(log.call_args))
            lock.release.assert_called_once()
            self.assertNotIn((1, 2, "region", "name"), instances._exec_running)

    def test_routes_require_admin(self):
        for route in (instances.update_login_password, instances.reopen_ports, instances.check_firewall):
            self.assertIs(inspect.signature(route).parameters["user"].default.dependency, get_current_admin)
