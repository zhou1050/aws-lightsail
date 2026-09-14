import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import HTTPException

from app.routers import instances
from app.schemas import InstanceCreate, InstanceSettingsUpdate
from app.services import ip_monitor


def _setting() -> SimpleNamespace:
    return SimpleNamespace(
        id=10,
        user_id=1,
        credential_id=2,
        region="ap-northeast-1",
        instance_name="udp-node",
        monitor_enabled=True,
        monitor_status="healthy",
        monitor_last_checked_at=None,
        monitor_port=443,
        monitor_failures=2,
        monitor_failure_threshold=3,
        monitor_message=None,
        auto_change_ip=True,
        xiaov2board_node_id=7,
        xiaov2board_node_type="v2node",
        monitor_last_change_at=None,
        monitor_cooldown_minutes=360,
        active_entry_id=None,
        entry_last_failover_at=None,
        entry_failover_cooldown_minutes=10,
        entry_failover_max_changes_per_day=12,
    )


def _panel_node(*, protocol: str, online: bool) -> dict:
    return {
        "id": 7,
        "type": "v2node",
        "protocol": protocol,
        "available_status": 1 if online else 0,
    }


def _monitor_db() -> MagicMock:
    user = SimpleNamespace(id=1, username="admin")
    credential = SimpleNamespace(id=2, user_id=1)
    db = MagicMock()
    db.query.return_value.filter.return_value.first.side_effect = [user, credential]
    return db


class UdpPanelOnlyMonitorTest(unittest.TestCase):
    @patch("app.services.ip_monitor.notifications.send_notification")
    @patch("app.services.ip_monitor._rotate_with_rollback")
    @patch("app.services.ip_monitor._try_entry_failover")
    @patch("app.services.ip_monitor.probe_tcp")
    @patch("app.services.ip_monitor.ls.get_instance")
    @patch("app.services.ip_monitor.get_credential_keys", return_value=("ak", "sk"))
    def test_hysteria2_online_uses_panel_only_without_tcp_or_rotation(
        self, _keys, get_instance, probe, failover, rotate, notify
    ):
        get_instance.return_value = {
            "state": "running",
            "public_ip": "198.51.100.8",
            "is_static_ip": True,
            "static_ip_name": "sip",
        }
        setting = _setting()

        ip_monitor._check_one(
            _monitor_db(), setting, [_panel_node(protocol="hysteria2", online=True)]
        )

        self.assertEqual(setting.monitor_status, "panel_only")
        self.assertEqual(setting.monitor_failures, 0)
        self.assertIn("UDP 协议无法 TCP 探测，仅依据面板心跳", setting.monitor_message)
        probe.assert_not_called()
        failover.assert_not_called()
        rotate.assert_not_called()
        notify.assert_not_called()

    @patch("app.services.ip_monitor.notifications.send_notification")
    @patch("app.services.ip_monitor._rotate_with_rollback")
    @patch("app.services.ip_monitor._try_entry_failover")
    @patch("app.services.ip_monitor.probe_tcp")
    @patch("app.services.ip_monitor.ls.get_instance")
    @patch("app.services.ip_monitor.get_credential_keys", return_value=("ak", "sk"))
    def test_hysteria2_offline_alerts_without_tcp_rotation_or_failover(
        self, _keys, get_instance, probe, failover, rotate, notify
    ):
        get_instance.return_value = {
            "state": "running",
            "public_ip": "198.51.100.8",
            "is_static_ip": True,
            "static_ip_name": "sip",
        }
        setting = _setting()

        ip_monitor._check_one(
            _monitor_db(), setting, [_panel_node(protocol="hysteria2", online=False)]
        )

        self.assertEqual(setting.monitor_status, "panel_down")
        self.assertEqual(setting.monitor_failures, 0)
        self.assertIn("只告警，不切换入口或更换 IP", setting.monitor_message)
        probe.assert_not_called()
        failover.assert_not_called()
        rotate.assert_not_called()
        notify.assert_called_once()

    @patch("app.services.ip_monitor._daily_change_count", return_value=0)
    @patch("app.services.ip_monitor._rotate_with_rollback")
    @patch("app.services.ip_monitor.probe_tcp")
    @patch("app.services.ip_monitor.ls.get_instance")
    @patch("app.services.ip_monitor.get_credential_keys", return_value=("ak", "sk"))
    def test_tcp_protocol_keeps_existing_dual_signal_rotation(
        self, _keys, get_instance, probe, rotate, _daily_count
    ):
        get_instance.return_value = {
            "state": "running",
            "public_ip": "198.51.100.8",
            "is_static_ip": True,
            "static_ip_name": "sip",
        }
        probe.return_value = {"reachable": False, "message": "TCP fail"}
        setting = _setting()

        ip_monitor._check_one(
            _monitor_db(), setting, [_panel_node(protocol="vless", online=True)]
        )

        probe.assert_called_once_with("198.51.100.8", 443)
        self.assertEqual(setting.monitor_status, "signal_mismatch")
        rotate.assert_called_once()


class UdpAutoChangeSettingsTest(unittest.IsolatedAsyncioTestCase):
    async def test_enabling_auto_change_for_udp_node_returns_400(self):
        user = SimpleNamespace(id=1, is_admin=True)
        credential = SimpleNamespace(id=2, account_label="test")
        setting = _setting()
        db = MagicMock()

        with (
            patch.object(instances, "_keys", return_value=("ak", "sk", credential)),
            patch.object(instances, "get_setting", return_value=setting),
            patch.object(instances, "_validate_unique_node_binding"),
            patch.object(
                instances.xiaov2board,
                "list_nodes",
                return_value=[_panel_node(protocol="tuic", online=True)],
            ) as list_nodes,
        ):
            with self.assertRaises(HTTPException) as raised:
                await instances.update_settings(
                    "ap-northeast-1",
                    "udp-node",
                    InstanceSettingsUpdate(
                        monitor_enabled=True,
                        auto_change_ip=True,
                    ),
                    user=user,
                    db=db,
                )

        self.assertEqual(raised.exception.status_code, 400)
        self.assertIn("UDP 协议", raised.exception.detail)
        list_nodes.assert_called_once_with()
        db.commit.assert_not_called()

    async def test_udp_auto_deploy_with_auto_change_returns_400_before_mutation(self):
        user = SimpleNamespace(id=1, is_admin=True)
        credential = SimpleNamespace(id=2, account_label="test")
        lock = MagicMock()
        lock.acquire.return_value = True
        body = InstanceCreate(
            region="ap-northeast-1",
            instance_name="udp-node",
            blueprint_id="ubuntu_24_04",
            bundle_id="nano_3_0",
            allocate_static_ip=True,
            xiaov2board_template_id=31,
            monitor_enabled=True,
            auto_change_ip=True,
            auto_deploy_v2node=True,
        )

        with (
            patch.object(instances, "_keys", return_value=("ak", "sk", credential)),
            patch.object(instances, "_validate_unique_node_binding", return_value=None),
            patch.object(instances, "encrypt_secret", return_value="encrypted"),
            patch.object(instances, "instance_operation_lock", return_value=lock),
            patch.object(
                instances.xiaov2board,
                "agent_install_config",
                return_value=("https://panel.example.com", "server-token"),
            ),
            patch.object(
                instances.xiaov2board,
                "get_auto_deploy_template_profile",
                return_value={
                    "profile": "direct-generic",
                    "transport": "udp",
                    "listen_port": 24443,
                    "cert_mode": "self",
                },
            ),
            patch.object(
                instances.xiaov2board,
                "get_template_launch_context",
                return_value={
                    "requirements": {
                        "cert_mode": "self",
                        "needs_domain": False,
                        "needs_reality_sni": False,
                        "has_fixed_reality_sni": False,
                    },
                    "health": {"has_errors": False, "issues": []},
                    "profile": {
                        "profile": "direct-generic",
                        "transport": "udp",
                        "listen_port": 24443,
                        "cert_mode": "self",
                    },
                },
            ),
            patch.object(instances.ls, "create_instance") as create_aws,
            patch.object(
                instances.xiaov2board, "create_node_from_template"
            ) as create_panel_node,
        ):
            with self.assertRaises(HTTPException) as raised:
                await instances.create_instance(body, user=user, db=MagicMock())

        self.assertEqual(raised.exception.status_code, 400)
        self.assertIn("UDP 协议", raised.exception.detail)
        create_aws.assert_not_called()
        create_panel_node.assert_not_called()
        lock.release.assert_called_once()


if __name__ == "__main__":
    unittest.main()
