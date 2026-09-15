import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import HTTPException

from app.routers import instances
from app.schemas import InstanceCreate, InstanceSettingsUpdate
from app.services import ip_monitor
from app.services.node_endpoint import EndpointPlan

_PANEL_PLAN = EndpointPlan("v2node", 7, "198.51.100.8", "panel")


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


class UdpIpProbeMonitorTest(unittest.TestCase):
    RUNNING = {
        "state": "running",
        "public_ip": "198.51.100.8",
        "is_static_ip": True,
        "static_ip_name": "sip",
    }

    @patch("app.services.ip_monitor._rotate_with_rollback")
    @patch("app.services.ip_monitor.probe_tcp")
    @patch("app.services.ip_monitor.ls.get_instance")
    @patch("app.services.ip_monitor.get_credential_keys", return_value=("ak", "sk"))
    def test_hysteria2_refused_tcp_means_ip_reachable_and_healthy(
        self, _keys, get_instance, probe, rotate
    ):
        get_instance.return_value = self.RUNNING
        probe.return_value = {"reachable": True, "refused": True, "message": "TCP 198.51.100.8:443 被拒绝，UDP 协议按 IP 可达处理"}
        setting = _setting()

        ip_monitor._check_one(
            _monitor_db(), setting, [_panel_node(protocol="hysteria2", online=True)]
        )

        probe.assert_called_once_with("198.51.100.8", 443, refused_is_reachable=True)
        self.assertEqual(setting.monitor_status, "healthy")
        self.assertEqual(setting.monitor_failures, 0)
        rotate.assert_not_called()

    @patch("app.services.ip_monitor.node_endpoint.plan_ip_change", return_value=_PANEL_PLAN)
    @patch("app.services.ip_monitor._daily_change_count", return_value=0)
    @patch("app.services.ip_monitor._rotate_with_rollback")
    @patch("app.services.ip_monitor.probe_tcp")
    @patch("app.services.ip_monitor.ls.get_instance")
    @patch("app.services.ip_monitor.get_credential_keys", return_value=("ak", "sk"))
    def test_hysteria2_timeout_with_panel_online_rotates_with_udp_verification(
        self, _keys, get_instance, probe, rotate, _daily_count, _plan
    ):
        get_instance.return_value = self.RUNNING
        probe.return_value = {"reachable": False, "message": "TCP 198.51.100.8:443 不可达: timed out"}
        setting = _setting()

        ip_monitor._check_one(
            _monitor_db(), setting, [_panel_node(protocol="hysteria2", online=True)]
        )

        probe.assert_called_once_with("198.51.100.8", 443, refused_is_reachable=True)
        self.assertEqual(setting.monitor_status, "signal_mismatch")
        self.assertIn("hysteria2 为 UDP 协议，TCP 连续超时但面板心跳在线", setting.monitor_message)
        rotate.assert_called_once()
        self.assertTrue(rotate.call_args.kwargs["refused_is_reachable"])

    @patch("app.services.ip_monitor.notifications.send_notification")
    @patch("app.services.ip_monitor._rotate_with_rollback")
    @patch("app.services.ip_monitor.probe_tcp")
    @patch("app.services.ip_monitor.ls.get_instance")
    @patch("app.services.ip_monitor.get_credential_keys", return_value=("ak", "sk"))
    def test_tuic_timeout_with_panel_offline_only_alerts(
        self, _keys, get_instance, probe, rotate, notify
    ):
        get_instance.return_value = self.RUNNING
        probe.return_value = {"reachable": False, "message": "timeout"}
        setting = _setting()

        ip_monitor._check_one(
            _monitor_db(), setting, [_panel_node(protocol="tuic", online=False)]
        )

        self.assertEqual(setting.monitor_status, "service_down")
        rotate.assert_not_called()
        notify.assert_called_once()

    @patch("app.services.ip_monitor.node_endpoint.plan_ip_change", return_value=_PANEL_PLAN)
    @patch("app.services.ip_monitor._daily_change_count", return_value=0)
    @patch("app.services.ip_monitor._rotate_with_rollback")
    @patch("app.services.ip_monitor.probe_tcp")
    @patch("app.services.ip_monitor.ls.get_instance")
    @patch("app.services.ip_monitor.get_credential_keys", return_value=("ak", "sk"))
    def test_tcp_protocol_keeps_strict_tcp_and_dual_signal_rotation(
        self, _keys, get_instance, probe, rotate, _daily_count, _plan
    ):
        get_instance.return_value = self.RUNNING
        probe.return_value = {"reachable": False, "message": "TCP fail"}
        setting = _setting()

        ip_monitor._check_one(
            _monitor_db(), setting, [_panel_node(protocol="anytls", online=True)]
        )

        probe.assert_called_once_with("198.51.100.8", 443, refused_is_reachable=False)
        self.assertEqual(setting.monitor_status, "signal_mismatch")
        self.assertIn("单向封锁", setting.monitor_message)
        rotate.assert_called_once()
        self.assertFalse(rotate.call_args.kwargs["refused_is_reachable"])


class ProbeTcpRefusedSemanticsTest(unittest.TestCase):
    @patch("app.services.ip_monitor.socket.create_connection", side_effect=ConnectionRefusedError(111, "refused"))
    def test_refused_is_reachable_only_for_udp_semantics(self, _connect):
        udp = ip_monitor.probe_tcp("203.0.113.10", 443, timeout=1, refused_is_reachable=True)
        self.assertTrue(udp["reachable"])
        self.assertTrue(udp["refused"])
        self.assertIn("被拒绝，UDP 协议按 IP 可达处理", udp["message"])

        strict = ip_monitor.probe_tcp("203.0.113.10", 443, timeout=1)
        self.assertFalse(strict["reachable"])

    @patch("app.services.ip_monitor.socket.create_connection", side_effect=TimeoutError("timed out"))
    def test_timeout_is_unreachable_even_for_udp(self, _connect):
        result = ip_monitor.probe_tcp("203.0.113.10", 443, timeout=1, refused_is_reachable=True)
        self.assertFalse(result["reachable"])
        self.assertNotIn("inconclusive", result)

    def test_rotation_verification_passes_udp_semantics_to_new_ip_probe(self):
        lock = MagicMock()
        lock.acquire.return_value = True
        setting = _setting()
        with (
            patch("app.services.ip_monitor.instance_operation_lock", return_value=lock),
            patch("app.services.ip_monitor.ls.change_static_ip", return_value={
                "new_ip": "203.0.113.20", "old_static_ip_name": "old-sip", "static_ip_name": "new-sip",
            }),
            patch("app.services.ip_monitor.probe_tcp", return_value={"reachable": True, "message": "refused ok"}) as probe,
            patch("app.services.ip_monitor.xiaov2board.sync_node_ip"),
            patch("app.services.ip_monitor.ls.release_static_ip"),
            patch("app.services.ip_monitor.instance_cache.invalidate"),
            patch("app.services.ip_monitor.notifications.send_notification"),
        ):
            changed = ip_monitor._rotate_with_rollback(
                MagicMock(), setting, SimpleNamespace(id=1, username="admin"), SimpleNamespace(id=2),
                "ak", "sk", "198.51.100.8", refused_is_reachable=True,
            )

        self.assertTrue(changed)
        probe.assert_called_once_with("203.0.113.20", 443, refused_is_reachable=True)


class UdpAutoChangeSettingsTest(unittest.IsolatedAsyncioTestCase):
    async def test_enabling_auto_change_for_udp_node_is_allowed(self):
        user = SimpleNamespace(id=1, is_admin=True, auto_stop_on_limit_default=False)
        credential = SimpleNamespace(id=2, account_label="test")
        setting = _setting()
        setting.auto_change_ip = False
        db = MagicMock()

        with (
            patch.object(instances, "_external_setting_for_aws_route", return_value=None),
            patch.object(instances, "_keys", return_value=("ak", "sk", credential)),
            patch.object(instances, "get_setting", return_value=setting),
            patch.object(instances, "_validate_unique_node_binding"),
            patch.object(instances.xiaov2board, "list_nodes") as list_nodes,
            patch.object(instances.ls, "get_instance", return_value={"name": "udp-node"}),
            patch.object(instances, "_to_out", return_value="saved"),
        ):
            result = await instances.update_settings(
                "ap-northeast-1",
                "udp-node",
                InstanceSettingsUpdate(monitor_enabled=True, auto_change_ip=True),
                user=user,
                db=db,
            )

        self.assertEqual(result, "saved")
        self.assertTrue(setting.auto_change_ip)
        list_nodes.assert_not_called()
        db.commit.assert_called_once()

    async def test_udp_auto_deploy_with_auto_change_is_not_rejected_for_udp(self):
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
            patch.object(
                instances.ls,
                "build_instance_user_data",
                side_effect=RuntimeError("reached user-data preflight"),
            ),
        ):
            with self.assertRaises(Exception) as raised:
                await instances.create_instance(body, user=user, db=MagicMock())

        self.assertNotIn("UDP 协议", str(getattr(raised.exception, "detail", raised.exception)))
        self.assertIn("reached user-data preflight", str(getattr(raised.exception, "detail", raised.exception)))
        create_aws.assert_not_called()
        create_panel_node.assert_not_called()


class NodeUsesUdpTest(unittest.IsolatedAsyncioTestCase):
    async def test_protocol_lookup_decides_udp_semantics_and_fails_strict(self):
        nodes = [_panel_node(protocol="hysteria2", online=True)]
        with patch.object(instances.xiaov2board, "list_nodes", return_value=nodes):
            self.assertTrue(await instances._node_uses_udp("v2node", 7))
        with patch.object(instances.xiaov2board, "list_nodes", return_value=[_panel_node(protocol="anytls", online=True)]):
            self.assertFalse(await instances._node_uses_udp("v2node", 7))
        with patch.object(instances.xiaov2board, "list_nodes", side_effect=RuntimeError("panel down")):
            self.assertFalse(await instances._node_uses_udp("v2node", 7))
        self.assertFalse(await instances._node_uses_udp(None, None))

class UdpEntryAndManualProbeTest(unittest.IsolatedAsyncioTestCase):
    def test_entry_probe_target_refused_semantics(self):
        from app.services import entry_points

        with patch("app.services.entry_points.socket.create_connection", side_effect=ConnectionRefusedError(111, "refused")):
            udp = entry_points.probe_target("203.0.113.10", 443, timeout=1, refused_is_reachable=True)
            strict = entry_points.probe_target("203.0.113.10", 443, timeout=1)
        self.assertTrue(udp["reachable"])
        self.assertIn("UDP 入口按 IP 可达处理", udp["message"])
        self.assertFalse(strict["reachable"])
        with patch("app.services.entry_points.socket.create_connection", side_effect=TimeoutError("timed out")):
            timeout = entry_points.probe_target("203.0.113.10", 443, timeout=1, refused_is_reachable=True)
        self.assertFalse(timeout["reachable"])

    def test_probe_entry_uses_entry_transport(self):
        from datetime import datetime, timezone

        from app.services import entry_points

        result = {"reachable": True, "dns_ok": True, "dns_summary": "ip", "message": "ok",
                  "checked_at": datetime.now(timezone.utc)}
        for transport, expected in (("udp", True), ("tcp", False)):
            row = SimpleNamespace(id=3, host="203.0.113.10", service_port=443, probe_port=None, transport=transport)
            with patch("app.services.entry_points.probe_target", return_value=result) as probe:
                entry_points.probe_entry(MagicMock(), row)
            self.assertEqual(probe.call_args.kwargs["refused_is_reachable"], expected)

    async def test_manual_probe_button_follows_bound_node_protocol(self):
        user = SimpleNamespace(id=1, is_admin=True)
        credential = SimpleNamespace(id=2)
        setting = _setting()
        for uses_udp in (True, False):
            with (
                patch.object(instances, "_keys", return_value=("ak", "sk", credential)),
                patch.object(instances.ls, "get_instance", return_value={"public_ip": "198.51.100.8"}),
                patch.object(instances, "get_setting", return_value=setting),
                patch.object(instances, "_node_uses_udp", return_value=uses_udp),
                patch.object(instances, "probe_tcp", return_value={
                    "reachable": True, "host": "198.51.100.8", "port": 443, "ip": "198.51.100.8",
                    "refused": uses_udp, "message": "ok",
                }) as probe,
            ):
                result = await instances.probe_instance(
                    "ap-northeast-1", "udp-node", port=443, credential_id=None, user=user, db=MagicMock()
                )
            probe.assert_called_once_with("198.51.100.8", 443, refused_is_reachable=uses_udp)
            self.assertTrue(result.reachable)

    async def test_manual_probe_without_setting_stays_strict(self):
        with (
            patch.object(instances, "_keys", return_value=("ak", "sk", SimpleNamespace(id=2))),
            patch.object(instances.ls, "get_instance", return_value={"public_ip": "198.51.100.8"}),
            patch.object(instances, "get_setting", return_value=None),
            patch.object(instances, "_node_uses_udp") as uses_udp,
            patch.object(instances, "probe_tcp", return_value={
                "reachable": False, "host": "198.51.100.8", "port": 443, "message": "refused",
            }) as probe,
        ):
            await instances.probe_instance(
                "ap-northeast-1", "node", port=443, credential_id=None,
                user=SimpleNamespace(id=1), db=MagicMock(),
            )
        uses_udp.assert_not_called()
        probe.assert_called_once_with("198.51.100.8", 443, refused_is_reachable=False)

if __name__ == "__main__":
    unittest.main()
