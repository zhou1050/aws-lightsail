import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch

from fastapi import HTTPException

from app.models import InstanceSetting
from app.routers import instances
from app.schemas import InstanceReplaceRequest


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
        active_entry_id=7,
        entry_failover_cooldown_minutes=12,
        entry_failover_max_changes_per_day=9,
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
        )

        self.assertEqual(old_setting.root_password_enc, "old-encrypted-password")
        self.assertEqual(new_setting.root_password_enc, "new-encrypted-password")
        self.assertNotEqual(new_setting.root_password_enc, old_setting.root_password_enc)

    async def test_full_success_moves_node_copies_settings_stops_without_delete(self):
        credential = SimpleNamespace(id=2, account_label="test")
        old_setting = _old_setting()
        db = MagicMock()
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
            patch.object(instances.ls, "build_instance_user_data"),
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
            patch.object(
                instances.xiaov2board,
                "get_auto_deploy_node_profile",
                return_value={"profile": "xhttp-auto", "host": "198.51.100.4"},
            ),
            patch.object(
                instances.xiaov2board,
                "agent_install_config",
                return_value=("https://panel.example.com", "server-token"),
            ),
            patch.object(instances.xiaov2board, "sync_node_ip") as sync_node_ip,
            patch.object(
                instances.node_endpoint.xiaov2board,
                "list_nodes",
                return_value=[{"id": 4, "type": "v2node", "host": "198.51.100.4"}],
            ),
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

        deploy_config = create_aws.call_args.args[-2]
        self.assertEqual(deploy_config.node_id, 4)
        sync_node_ip.assert_called_once_with("v2node", 4, "203.0.113.4")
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
            patch.object(instances.ls, "build_instance_user_data"),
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
            patch.object(
                instances.xiaov2board,
                "get_auto_deploy_node_profile",
                return_value={"profile": "xhttp-auto", "host": "198.51.100.4"},
            ),
            patch.object(
                instances.xiaov2board,
                "agent_install_config",
                return_value=("https://panel.example.com", "server-token"),
            ),
            patch.object(instances.xiaov2board, "sync_node_ip") as sync_node_ip,
            patch.object(
                instances.node_endpoint.xiaov2board,
                "list_nodes",
                return_value=[{"id": 4, "type": "v2node", "host": "198.51.100.4"}],
            ),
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
            patch.object(instances.ls, "build_instance_user_data"),
            patch.object(instances.ls, "create_instance") as create_aws,
            patch.object(
                instances.xiaov2board,
                "get_auto_deploy_node_profile",
                return_value={"profile": "xhttp-auto", "host": "hk1.example.com"},
            ),
            patch.object(
                instances.xiaov2board,
                "agent_install_config",
                return_value=("https://panel.example.com", "server-token"),
            ),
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
                    "ap-northeast-1", "old-node", _request(), credential_id=None, user=_user(), db=MagicMock()
                )

        self.assertEqual(raised.exception.status_code, 400)
        self.assertIn("换机前置校验失败", raised.exception.detail)
        self.assertIn("为避免把域名改成 IP", raised.exception.detail)
        create_aws.assert_not_called()
        sync_node_ip.assert_not_called()


if __name__ == "__main__":
    unittest.main()
