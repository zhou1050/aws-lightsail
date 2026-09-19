import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch

from fastapi import HTTPException

from app.models import InstanceSetting
from app.routers import instances
from app.schemas import InstanceReplaceRequest
from app.security import encrypt_secret as real_encrypt_secret
from app.services import startup_script as startup_scripts

SCRIPT_TEXT = "#!/bin/bash\necho hi\n"


def _user():
    return SimpleNamespace(id=1, is_admin=True)


def _request(**overrides):
    values = {"new_instance_name": "new-node"}
    values.update(overrides)
    return InstanceReplaceRequest(**values)


def _old_setting():
    return SimpleNamespace(
        monthly_limit_gb=1024.0,
        auto_stop_on_limit=True,
        root_password_enc="old-encrypted-password",
        note="migrate me",
        monitor_enabled=True,
        monitor_port=8443,
        monitor_failure_threshold=4,
        monitor_cooldown_minutes=180,
        auto_change_ip=True,
        xiaov2board_node_id=4,
        xiaov2board_node_type="v2node",
        startup_script=real_encrypt_secret(SCRIPT_TEXT),
        startup_script_mode="every_boot",
        startup_variables=None,
    )


def _old_raw():
    return {
        "name": "old-node",
        "region": "ap-northeast-1",
        "public_ip": "198.51.100.4",
        "blueprint_id": "ubuntu_24_04",
        "bundle_id": "nano_3_0",
        "availability_zone": "ap-northeast-1a",
    }


def _new_raw():
    return {
        "name": "new-node",
        "region": "ap-northeast-1",
        "public_ip": "203.0.113.4",
    }


def _no_default_db():
    db = MagicMock()
    db.get.return_value = None
    return db


class InstanceReplaceTest(unittest.IsolatedAsyncioTestCase):
    def test_new_setting_uses_fresh_password_instead_of_old_password(self):
        old_setting = _old_setting()

        new_setting = instances._build_replacement_setting(
            old_setting,
            user_id=1,
            credential_id=2,
            region="ap-northeast-1",
            instance_name="new-node",
            node_id=4,
            root_password_enc="new-encrypted-password",
            startup_applied_hash=startup_scripts.script_hash(SCRIPT_TEXT, "every_boot"),
        )

        self.assertEqual(old_setting.root_password_enc, "old-encrypted-password")
        self.assertEqual(new_setting.root_password_enc, "new-encrypted-password")
        self.assertNotEqual(new_setting.root_password_enc, old_setting.root_password_enc)
        self.assertEqual(new_setting.startup_script, old_setting.startup_script)
        self.assertEqual(new_setting.startup_script_mode, old_setting.startup_script_mode)
        self.assertEqual(
            new_setting.startup_script_applied_hash,
            startup_scripts.script_hash(SCRIPT_TEXT, "every_boot"),
        )

    async def test_full_success_moves_node_copies_settings_stops_without_delete(self):
        credential = SimpleNamespace(id=2, account_label="test")
        old_setting = _old_setting()
        db = MagicMock()
        db.get.return_value = None
        old_lock = MagicMock()
        new_lock = MagicMock()
        old_lock.acquire.return_value = True
        new_lock.acquire.return_value = True

        with (
            patch.object(instances, "_keys", return_value=("ak", "sk", credential)),
            patch.object(
                instances,
                "instance_operation_lock",
                side_effect=[old_lock, new_lock],
            ),
            patch.object(instances, "get_setting", side_effect=[old_setting, None]),
            patch.object(instances, "_generate_instance_password", return_value="NewPass9:@abcdefghij"),
            patch.object(instances, "encrypt_secret", return_value="new-encrypted-password"),
            patch.object(instances.ls, "list_instances_in_region", return_value=[]),
            patch.object(
                instances.ls,
                "get_instance",
                side_effect=[_old_raw(), _new_raw()],
            ),
            patch.object(
                instances.ls,
                "create_instance",
                return_value={
                    "name": "new-node",
                    "region": "ap-northeast-1",
                    "static_ip_name": "new-node-sip",
                    "message": "created",
                },
            ) as create_aws,
            patch.object(instances.ls, "stop_instance") as stop_old,
            patch.object(instances.ls, "start_instance") as start_old,
            patch.object(instances.ls, "delete_instance_and_static_ips") as delete_aws,
            patch.object(instances.xiaov2board, "sync_node_ip") as sync_node_ip,
            patch.object(
                instances.node_endpoint.xiaov2board,
                "list_nodes",
                return_value=[{"id": 4, "type": "v2node", "host": "198.51.100.4"}],
            ),
            patch.object(instances, "wait_until_reachable", return_value={"reachable": True, "message": "ok"}) as wait_ready,
            patch.object(instances.notifications, "send_notification") as notify,
            patch.object(instances.instance_cache, "drop"),
        ):
            result = await instances.replace_instance(
                "ap-northeast-1",
                "old-node",
                _request(),
                credential_id=2,
                user=_user(),
                db=db,
            )

        # AWS receives the decrypted script; the stored copy stays encrypted.
        self.assertEqual(create_aws.call_args.args[-2], SCRIPT_TEXT.strip())
        self.assertEqual(create_aws.call_args.args[-1], old_setting.startup_script_mode)
        sync_node_ip.assert_called_once_with("v2node", 4, "203.0.113.4")
        wait_ready.assert_called_once()
        self.assertEqual(wait_ready.call_args.args[:2], ("203.0.113.4", 8443))
        stop_old.assert_called_once_with("ak", "sk", "ap-northeast-1", "old-node")
        start_old.assert_not_called()
        delete_aws.assert_not_called()
        new_setting = next(
            call_item.args[0]
            for call_item in db.add.call_args_list
            if isinstance(call_item.args[0], InstanceSetting)
        )
        self.assertEqual(new_setting.monthly_limit_gb, 1024.0)
        self.assertTrue(new_setting.auto_stop_on_limit)
        self.assertEqual(new_setting.monitor_port, 8443)
        self.assertEqual(new_setting.note, "migrate me")
        self.assertEqual(new_setting.xiaov2board_node_id, 4)
        self.assertEqual(new_setting.startup_script, old_setting.startup_script)
        self.assertEqual(new_setting.startup_script_mode, old_setting.startup_script_mode)
        self.assertEqual(new_setting.root_password_enc, "new-encrypted-password")
        self.assertNotEqual(new_setting.root_password_enc, old_setting.root_password_enc)
        self.assertIsNone(old_setting.xiaov2board_node_id)
        self.assertIsNone(old_setting.xiaov2board_node_type)
        self.assertIn("已停止但未删除", result.message)
        notify.assert_called_once()
        old_lock.release.assert_called_once()
        new_lock.release.assert_called_once()

    async def test_unbound_instance_returns_400_without_creating_aws_resources(self):
        credential = SimpleNamespace(id=2, account_label="test")
        db = MagicMock()
        db.get.return_value = None
        old_lock = MagicMock()
        new_lock = MagicMock()
        old_lock.acquire.return_value = True
        new_lock.acquire.return_value = True

        with (
            patch.object(instances, "_keys", return_value=("ak", "sk", credential)),
            patch.object(
                instances,
                "instance_operation_lock",
                side_effect=[old_lock, new_lock],
            ),
            patch.object(instances, "get_setting", return_value=None),
            patch.object(instances.ls, "get_instance") as get_aws,
            patch.object(instances.ls, "create_instance") as create_aws,
            patch.object(instances.ls, "stop_instance") as stop_aws,
            patch.object(instances.ls, "start_instance") as start_aws,
            patch.object(instances.ls, "delete_instance_and_static_ips") as delete_aws,
        ):
            with self.assertRaises(HTTPException) as raised:
                await instances.replace_instance(
                    "ap-northeast-1",
                    "old-node",
                    _request(),
                    credential_id=2,
                    user=_user(),
                    db=db,
                )

        self.assertEqual(raised.exception.status_code, 400)
        get_aws.assert_not_called()
        create_aws.assert_not_called()
        stop_aws.assert_not_called()
        start_aws.assert_not_called()
        delete_aws.assert_not_called()

    async def test_failure_after_stop_restarts_old_and_restores_panel_host(self):
        credential = SimpleNamespace(id=2, account_label="test")
        old_setting = _old_setting()
        db = MagicMock()
        db.get.return_value = None
        db.commit.side_effect = [RuntimeError("database write failed"), None]
        old_lock = MagicMock()
        new_lock = MagicMock()
        old_lock.acquire.return_value = True
        new_lock.acquire.return_value = True

        with (
            patch.object(instances, "_keys", return_value=("ak", "sk", credential)),
            patch.object(
                instances,
                "instance_operation_lock",
                side_effect=[old_lock, new_lock],
            ),
            patch.object(instances, "get_setting", side_effect=[old_setting, None]),
            patch.object(instances, "_generate_instance_password", return_value="NewPass9:@abcdefghij"),
            patch.object(instances, "encrypt_secret", return_value="new-encrypted-password"),
            patch.object(instances.ls, "list_instances_in_region", return_value=[]),
            patch.object(
                instances.ls,
                "get_instance",
                side_effect=[_old_raw(), _new_raw()],
            ),
            patch.object(
                instances.ls,
                "create_instance",
                return_value={
                    "name": "new-node",
                    "region": "ap-northeast-1",
                    "static_ip_name": "new-node-sip",
                    "message": "created",
                },
            ),
            patch.object(instances.ls, "stop_instance") as stop_old,
            patch.object(instances.ls, "start_instance") as start_old,
            patch.object(instances.ls, "delete_instance_and_static_ips") as delete_aws,
            patch.object(instances.xiaov2board, "sync_node_ip") as sync_node_ip,
            patch.object(
                instances.node_endpoint.xiaov2board,
                "list_nodes",
                return_value=[{"id": 4, "type": "v2node", "host": "198.51.100.4"}],
            ),
            patch.object(instances, "wait_until_reachable", return_value={"reachable": True, "message": "ok"}),
            patch.object(instances.instance_cache, "drop"),
        ):
            with self.assertRaises(HTTPException) as raised:
                await instances.replace_instance(
                    "ap-northeast-1",
                    "old-node",
                    _request(),
                    credential_id=2,
                    user=_user(),
                    db=db,
                )

        self.assertEqual(raised.exception.status_code, 400)
        self.assertIn("新实例 new-node 已创建但部署未完成，请人工处理", raised.exception.detail)
        stop_old.assert_called_once()
        start_old.assert_called_once_with("ak", "sk", "ap-northeast-1", "old-node")
        self.assertEqual(
            sync_node_ip.call_args_list,
            [
                call("v2node", 4, "203.0.113.4"),
                call("v2node", 4, "198.51.100.4"),
            ],
        )
        delete_aws.assert_not_called()
        db.rollback.assert_called_once()


class ReplaceDomainHostTest(unittest.IsolatedAsyncioTestCase):
    async def test_unsafe_domain_host_is_refused_before_creating_new_instance(self):
        old_lock = MagicMock()
        new_lock = MagicMock()
        old_lock.acquire.return_value = True
        new_lock.acquire.return_value = True
        with (
            patch.object(instances, "_reject_external_aws_operation"),
            patch.object(instances, "_keys", return_value=("ak", "sk", SimpleNamespace(id=2, account_label="test"))),
            patch.object(instances, "instance_operation_lock", side_effect=[old_lock, new_lock]),
            patch.object(instances, "get_setting", side_effect=[_old_setting(), None]),
            patch.object(instances, "_generate_instance_password", return_value="NewPass9:@abcdefghij"),
            patch.object(instances, "encrypt_secret", return_value="new-encrypted-password"),
            patch.object(instances.ls, "list_instances_in_region", return_value=[]),
            patch.object(instances.ls, "get_instance", return_value=_old_raw()),
            patch.object(instances.ls, "create_instance") as create_aws,
            patch.object(
                instances.node_endpoint.xiaov2board,
                "list_nodes",
                return_value=[{"id": 4, "type": "v2node", "host": "hk1.example.com"}],
            ),
            patch.object(instances.node_endpoint.dnsmgr, "is_configured", return_value=False),
            patch.object(instances.xiaov2board, "sync_node_ip") as sync_node_ip,
        ):
            with self.assertRaises(HTTPException) as raised:
                await instances.replace_instance(
                    "ap-northeast-1", "old-node", _request(), credential_id=None, user=_user(), db=_no_default_db()
                )

        self.assertEqual(raised.exception.status_code, 400)
        self.assertIn("换机前置校验失败", raised.exception.detail)
        self.assertIn("为避免把域名改成 IP", raised.exception.detail)
        create_aws.assert_not_called()
        sync_node_ip.assert_not_called()


class ReplaceSafetyTest(unittest.IsolatedAsyncioTestCase):
    async def _replace(self, *, created, ready):
        credential = SimpleNamespace(id=2, account_label="test")
        db = MagicMock()
        db.get.return_value = None
        old_lock = MagicMock()
        new_lock = MagicMock()
        old_lock.acquire.return_value = True
        new_lock.acquire.return_value = True
        patches = {}
        with (
            patch.object(instances, "_keys", return_value=("ak", "sk", credential)),
            patch.object(instances, "instance_operation_lock", side_effect=[old_lock, new_lock]),
            patch.object(instances, "get_setting", side_effect=[_old_setting(), None]),
            patch.object(instances, "_generate_instance_password", return_value="NewPass9:@abcdefghij"),
            patch.object(instances, "encrypt_secret", return_value="new-encrypted-password"),
            patch.object(instances.ls, "list_instances_in_region", return_value=[]),
            patch.object(instances.ls, "get_instance", side_effect=[_old_raw(), _new_raw()]),
            patch.object(instances.ls, "create_instance", return_value=created),
            patch.object(instances.ls, "stop_instance") as stop_old,
            patch.object(instances.ls, "start_instance") as start_old,
            patch.object(instances.xiaov2board, "sync_node_ip") as sync_node_ip,
            patch.object(
                instances.node_endpoint.xiaov2board,
                "list_nodes",
                return_value=[{"id": 4, "type": "v2node", "host": "198.51.100.4"}],
            ),
            patch.object(instances, "wait_until_reachable", return_value=ready) as wait_ready,
            patch.object(instances.instance_cache, "drop"),
        ):
            with self.assertRaises(HTTPException) as raised:
                await instances.replace_instance(
                    "ap-northeast-1", "old-node", _request(), credential_id=2, user=_user(), db=db
                )
        return raised.exception, stop_old, start_old, sync_node_ip, wait_ready

    async def test_closed_firewall_stops_before_cutover_and_keeps_old_machine(self):
        created = {
            "name": "new-node",
            "region": "ap-northeast-1",
            "static_ip_name": "new-node-sip",
            "message": "created",
            "firewall_ok": False,
            "firewall_error": "Cannot change ports on Instance new-node because it is in an unknown state",
        }
        error, stop_old, start_old, sync_node_ip, wait_ready = await self._replace(
            created=created, ready={"reachable": True}
        )

        self.assertIn("新实例 new-node 已创建但部署未完成", error.detail)
        self.assertIn("防火墙未放行", error.detail)
        sync_node_ip.assert_not_called()
        wait_ready.assert_not_called()
        stop_old.assert_not_called()
        start_old.assert_not_called()

    async def test_new_machine_that_never_answers_rolls_node_back_and_keeps_old_running(self):
        created = {"name": "new-node", "region": "ap-northeast-1", "static_ip_name": "x", "message": "created"}
        error, stop_old, start_old, sync_node_ip, _ = await self._replace(
            created=created,
            ready={"reachable": False, "message": "TCP 203.0.113.4:8443 不可达: timed out"},
        )

        self.assertIn("没有就绪", error.detail)
        self.assertEqual(
            sync_node_ip.call_args_list,
            [call("v2node", 4, "203.0.113.4"), call("v2node", 4, "198.51.100.4")],
        )
        stop_old.assert_not_called()
        start_old.assert_not_called()


if __name__ == "__main__":
    unittest.main()
