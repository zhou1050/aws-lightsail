import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import HTTPException

from app.models import InstanceSetting, User
from app.routers import external_nodes, instances
from app.schemas import ExternalNodeCreate, ExternalNodeUpdate, InstanceReplaceRequest
from app.services import ip_monitor


def _external_setting(**overrides):
    values = {
        "id": 10,
        "user_id": 1,
        "credential_id": None,
        "region": "external-region",
        "instance_name": "external-node",
        "external_host": "198.51.100.30",
        "monitor_enabled": True,
        "monitor_status": "healthy",
        "monitor_last_checked_at": None,
        "monitor_port": 443,
        "monitor_failures": 0,
        "monitor_failure_threshold": 3,
        "monitor_message": None,
        "auto_change_ip": False,
        "xiaov2board_node_id": 7,
        "xiaov2board_node_type": "v2node",
        "monitor_last_change_at": None,
        "monitor_cooldown_minutes": 360,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _panel_node(online=True):
    return {
        "id": 7,
        "type": "v2node",
        "protocol": "vless",
        "available_status": 1 if online else 0,
    }


class ExternalMonitorTests(unittest.TestCase):
    @patch("app.services.ip_monitor.ls.change_static_ip")
    @patch("app.services.ip_monitor.instance_operation_lock")
    def test_rotation_helper_has_its_own_external_node_guard(self, operation_lock, change_ip):
        setting = _external_setting()

        changed = ip_monitor._rotate_with_rollback(
            MagicMock(),
            setting,
            SimpleNamespace(id=1, username="admin"),
            SimpleNamespace(id=2),
            "ak",
            "sk",
            setting.external_host,
        )

        self.assertFalse(changed)
        self.assertEqual(setting.monitor_status, "external_alert")
        operation_lock.assert_not_called()
        change_ip.assert_not_called()

    @patch("app.services.ip_monitor.ls.get_instance")
    @patch("app.services.ip_monitor.get_credential_keys")
    @patch("app.services.ip_monitor.probe_tcp")
    def test_external_node_is_probed_without_any_aws_call(self, probe, keys, get_instance):
        probe.return_value = {"reachable": True, "message": "TCP 可达"}
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = SimpleNamespace(
            id=1, username="admin"
        )
        setting = _external_setting()

        ip_monitor._check_one(db, setting, [_panel_node(online=True)])

        probe.assert_called_once_with("198.51.100.30", 443, refused_is_reachable=False)
        keys.assert_not_called()
        get_instance.assert_not_called()
        self.assertEqual(setting.monitor_status, "healthy")

    @patch("app.services.ip_monitor.notifications.send_notification")
    @patch("app.services.ip_monitor._rotate_with_rollback")
    @patch("app.services.ip_monitor.ls.get_instance")
    @patch("app.services.ip_monitor.get_credential_keys")
    @patch("app.services.ip_monitor.probe_tcp")
    def test_external_signal_mismatch_only_alerts_and_never_rotates_ip(
        self, probe, keys, get_instance, rotate, _notify
    ):
        setting = _external_setting(monitor_failures=2)
        user_query = MagicMock()
        user_query.filter.return_value.first.return_value = SimpleNamespace(
            id=1, username="admin"
        )
        db = MagicMock()
        db.query.side_effect = lambda model: (
            user_query if model is User else MagicMock()
        )
        probe.return_value = {"reachable": False, "message": "TCP 不可达"}

        ip_monitor._check_one(db, setting, [_panel_node(online=True)])

        keys.assert_not_called()
        get_instance.assert_not_called()
        rotate.assert_not_called()
        self.assertEqual(setting.monitor_status, "external_alert")


class ExternalApiGuardTests(unittest.IsolatedAsyncioTestCase):
    async def test_enabling_auto_change_ip_returns_400(self):
        setting = _external_setting()
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = setting

        with self.assertRaises(HTTPException) as raised:
            external_nodes.update_external_node(
                10,
                ExternalNodeUpdate(auto_change_ip=True),
                user=SimpleNamespace(id=1, is_admin=True),
                db=db,
            )

        self.assertEqual(raised.exception.status_code, 400)
        self.assertIn("外部节点不支持", raised.exception.detail)
        db.commit.assert_not_called()

    async def test_start_change_ip_and_replace_routes_reject_external_node(self):
        user = SimpleNamespace(id=1)
        db = MagicMock()
        external = _external_setting()
        operations = (
            instances.start_instance(
                external.region,
                external.instance_name,
                credential_id=None,
                user=user,
                db=db,
            ),
            instances.change_ip(
                external.region,
                external.instance_name,
                credential_id=None,
                user=user,
                db=db,
            ),
            instances.replace_instance(
                external.region,
                external.instance_name,
                InstanceReplaceRequest(new_instance_name="replacement-node"),
                credential_id=None,
                user=user,
                db=db,
            ),
        )
        with (
            patch.object(instances, "_external_setting_for_aws_route", return_value=external),
            patch.object(instances, "_keys") as keys,
        ):
            for operation in operations:
                with self.assertRaises(HTTPException) as raised:
                    await operation
                self.assertEqual(raised.exception.status_code, 400)
                self.assertIn("外部节点只支持监控", raised.exception.detail)
        keys.assert_not_called()

    async def test_aws_instance_start_behavior_is_unchanged(self):
        user = SimpleNamespace(id=1)
        credential = SimpleNamespace(id=2)
        db = MagicMock()
        lock = MagicMock()
        lock.acquire.return_value = True
        with (
            patch.object(instances, "_keys", return_value=("ak", "sk", credential)),
            patch.object(instances, "instance_operation_lock", return_value=lock),
            patch.object(instances.ls, "start_instance") as start,
        ):
            result = await instances.start_instance(
                "ap-northeast-1",
                "aws-node",
                credential_id=2,
                user=user,
                db=db,
            )

        start.assert_called_once_with("ak", "sk", "ap-northeast-1", "aws-node")
        self.assertIn("开机请求已提交", result.message)
        lock.release.assert_called_once()


class ExternalDuplicateNameTests(unittest.TestCase):
    def test_duplicate_external_name_is_rejected_in_application_layer(self):
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = _external_setting()
        body = ExternalNodeCreate(
            name="external-node",
            region="external-region",
            external_host="198.51.100.30",
        )

        with self.assertRaises(HTTPException) as raised:
            external_nodes.create_external_node(
                body,
                user=SimpleNamespace(id=1, is_admin=True),
                db=db,
            )

        self.assertEqual(raised.exception.status_code, 409)
        self.assertIn("同名外部节点", raised.exception.detail)
        db.flush.assert_not_called()

    def test_model_credential_id_is_nullable(self):
        self.assertTrue(InstanceSetting.__table__.c.credential_id.nullable)


if __name__ == "__main__":
    unittest.main()
