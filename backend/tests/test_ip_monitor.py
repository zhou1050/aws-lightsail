import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services import ip_monitor
from app.services.node_endpoint import EndpointPlan
from app.services.ip_monitor import probe_tcp

_PANEL_PLAN = EndpointPlan("v2node", 7, "198.51.100.8", "panel")
_DNS_PLAN = EndpointPlan(
    "v2node", 7, "edge.example.com", "dns", domain_id=3, record_id="record-7"
)


class TcpProbeTest(unittest.TestCase):
    @patch("app.services.ip_monitor.socket.create_connection")
    def test_probe_success(self, connect):
        connect.return_value.__enter__.return_value = MagicMock()
        result = probe_tcp("203.0.113.10", 443, timeout=1)
        self.assertTrue(result["reachable"])
        self.assertEqual(result["port"], 443)

    @patch("app.services.ip_monitor.socket.create_connection", side_effect=TimeoutError("timeout"))
    def test_probe_failure(self, _connect):
        result = probe_tcp("203.0.113.10", 443, timeout=1)
        self.assertFalse(result["reachable"])
        self.assertIn("不可达", result["message"])


class DualSignalTest(unittest.TestCase):
    @staticmethod
    def make_setting():
        return SimpleNamespace(
            user_id=1,
            credential_id=2,
            region="ap-northeast-1",
            instance_name="node-1",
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
            rotation_verify_failures=0,
        )

    def setUp(self):
        patcher = patch("app.services.ip_monitor.ls.instance_port_open", return_value=True)
        self.port_open = patcher.start()
        self.addCleanup(patcher.stop)

    def test_panel_host_rotation_syncs_new_ip_to_the_node(self):
        lock = MagicMock()
        lock.acquire.return_value = True
        setting = self.make_setting()
        user = SimpleNamespace(id=1, username="admin")
        cred = SimpleNamespace(id=2)
        db = MagicMock()
        with (
            patch("app.services.ip_monitor.instance_operation_lock", return_value=lock),
            patch(
                "app.services.ip_monitor.ls.change_static_ip",
                return_value={
                    "new_ip": "203.0.113.20",
                    "old_static_ip_name": "old-sip",
                    "static_ip_name": "new-sip",
                },
            ),
            patch(
                "app.services.ip_monitor.probe_tcp",
                return_value={"reachable": True, "message": "ok"},
            ),
            patch("app.services.ip_monitor.ls.release_static_ip"),
            patch("app.services.ip_monitor.xiaov2board.sync_node_ip") as sync,
            patch("app.services.ip_monitor.instance_cache.invalidate"),
            patch("app.services.ip_monitor.notifications.send_notification"),
        ):
            changed = ip_monitor._rotate_with_rollback(
                db,
                setting,
                user,
                cred,
                "ak",
                "sk",
                "198.51.100.8",
                endpoint_plan=_PANEL_PLAN,
            )

        self.assertTrue(changed)
        sync.assert_called_once_with("v2node", 7, "203.0.113.20")
        self.assertEqual(setting.monitor_status, "healthy")

    def test_dns_managed_rotation_updates_dns_without_touching_panel(self):
        lock = MagicMock()
        lock.acquire.return_value = True
        setting = self.make_setting()
        user = SimpleNamespace(id=1, username="admin")
        cred = SimpleNamespace(id=2)
        db = MagicMock()
        events = []

        def probe(*_args, **_kwargs):
            events.append("probe")
            return {"reachable": True, "message": "ok"}

        def update(*_args, **_kwargs):
            events.append("dns")
            return {"old_value": "198.51.100.8", "new_value": "203.0.113.20"}

        with (
            patch("app.services.ip_monitor.instance_operation_lock", return_value=lock),
            patch(
                "app.services.ip_monitor.ls.change_static_ip",
                return_value={
                    "new_ip": "203.0.113.20",
                    "old_static_ip_name": "old-sip",
                    "static_ip_name": "new-sip",
                },
            ),
            patch("app.services.ip_monitor.probe_tcp", side_effect=probe),
            patch(
                "app.services.ip_monitor.node_endpoint.dnsmgr.update_record",
                side_effect=update,
            ) as dns_update,
            patch(
                "app.services.ip_monitor.node_endpoint.dnsmgr.existing_a_records",
                return_value=[{"RecordId": "record-7", "Name": "edge", "Type": "A", "Value": "203.0.113.20"}],
            ),
            patch("app.services.ip_monitor.ls.release_static_ip"),
            patch("app.services.ip_monitor.xiaov2board.sync_node_ip") as sync,
            patch("app.services.ip_monitor.instance_cache.invalidate"),
            patch("app.services.ip_monitor.notifications.send_notification"),
        ):
            changed = ip_monitor._rotate_with_rollback(
                db,
                setting,
                user,
                cred,
                "ak",
                "sk",
                "198.51.100.8",
                endpoint_plan=_DNS_PLAN,
            )

        self.assertTrue(changed)
        self.assertEqual(events, ["probe", "dns"])
        dns_update.assert_called_once_with(3, "record-7", "203.0.113.20")
        sync.assert_not_called()
        self.assertEqual(setting.monitor_status, "dns_propagating")

    def test_dns_update_failure_rolls_aws_back(self):
        lock = MagicMock()
        lock.acquire.return_value = True
        setting = self.make_setting()
        with (
            patch("app.services.ip_monitor.instance_operation_lock", return_value=lock),
            patch(
                "app.services.ip_monitor.ls.change_static_ip",
                return_value={
                    "new_ip": "203.0.113.20",
                    "old_static_ip_name": "old-sip",
                    "static_ip_name": "new-sip",
                },
            ),
            patch(
                "app.services.ip_monitor.probe_tcp",
                return_value={"reachable": True, "message": "ok"},
            ),
            patch(
                "app.services.ip_monitor.node_endpoint.dnsmgr.update_record",
                side_effect=RuntimeError("签名错误"),
            ),
            patch("app.services.ip_monitor.ls.restore_static_ip_change") as restore,
            patch("app.services.ip_monitor.xiaov2board.sync_node_ip") as sync,
            patch("app.services.ip_monitor.notifications.send_notification"),
        ):
            changed = ip_monitor._rotate_with_rollback(
                MagicMock(),
                setting,
                SimpleNamespace(id=1, username="admin"),
                SimpleNamespace(id=2),
                "ak",
                "sk",
                "198.51.100.8",
                endpoint_plan=_DNS_PLAN,
            )

        self.assertFalse(changed)
        restore.assert_called_once_with(
            "ak", "sk", "ap-northeast-1", "node-1", "old-sip", "new-sip"
        )
        sync.assert_not_called()

    @patch("app.services.ip_monitor.node_endpoint.plan_ip_change", return_value=_PANEL_PLAN)
    @patch("app.services.ip_monitor._daily_change_count", return_value=0)
    @patch("app.services.ip_monitor._rotate_with_rollback")
    @patch(
        "app.services.ip_monitor.xiaov2board.get_node_status_from_nodes",
        return_value={"online": True},
    )
    @patch("app.services.ip_monitor.probe_tcp", return_value={"reachable": False, "message": "fail"})
    @patch("app.services.ip_monitor.ls.get_instance")
    @patch("app.services.ip_monitor.get_credential_keys", return_value=("ak", "sk"))
    def test_online_panel_heartbeat_allows_rotation(
        self, _keys, get_instance, _probe, _node, rotate, _count, _plan
    ):
        get_instance.return_value = {
            "state": "running",
            "public_ip": "198.51.100.8",
            "is_static_ip": True,
            "static_ip_name": "sip",
        }
        user = SimpleNamespace(id=1, username="admin")
        cred = SimpleNamespace(id=2, user_id=1)
        db = MagicMock()
        db.query.return_value.filter.return_value.first.side_effect = [user, cred]
        setting = self.make_setting()

        ip_monitor._check_one(db, setting, [])

        rotate.assert_called_once()
        self.assertEqual(setting.monitor_status, "signal_mismatch")

    @patch("app.services.ip_monitor.notifications.send_notification")
    @patch("app.services.ip_monitor._rotate_with_rollback")
    @patch(
        "app.services.ip_monitor.xiaov2board.get_node_status_from_nodes",
        return_value={"online": False},
    )
    @patch("app.services.ip_monitor.probe_tcp", return_value={"reachable": False, "message": "fail"})
    @patch("app.services.ip_monitor.ls.get_instance")
    @patch("app.services.ip_monitor.get_credential_keys", return_value=("ak", "sk"))
    def test_both_failed_signals_alert_without_rotation(
        self, _keys, get_instance, _probe, _node, rotate, notify
    ):
        get_instance.return_value = {
            "state": "running",
            "public_ip": "198.51.100.8",
            "is_static_ip": True,
            "static_ip_name": "sip",
        }
        user = SimpleNamespace(id=1, username="admin")
        cred = SimpleNamespace(id=2, user_id=1)
        db = MagicMock()
        db.query.return_value.filter.return_value.first.side_effect = [user, cred]
        setting = self.make_setting()

        ip_monitor._check_one(db, setting, [])

        self.assertEqual(setting.monitor_status, "service_down")
        rotate.assert_not_called()
        notify.assert_called_once()

    @patch("app.services.ip_monitor.notifications.send_notification")
    @patch(
        "app.services.ip_monitor.xiaov2board.get_node_status_from_nodes",
        return_value={"online": False},
    )
    @patch("app.services.ip_monitor.probe_tcp", return_value={"reachable": True, "message": "ok"})
    @patch("app.services.ip_monitor.ls.get_instance")
    @patch("app.services.ip_monitor.get_credential_keys", return_value=("ak", "sk"))
    def test_panel_down_notifies_without_rotating(
        self, _keys, get_instance, _probe, _node, notify
    ):
        get_instance.return_value = {
            "state": "running",
            "public_ip": "198.51.100.8",
            "is_static_ip": True,
            "static_ip_name": "sip",
        }
        user = SimpleNamespace(id=1, username="admin")
        cred = SimpleNamespace(id=2, user_id=1)
        db = MagicMock()
        db.query.return_value.filter.return_value.first.side_effect = [user, cred]
        setting = self.make_setting()

        ip_monitor._check_one(db, setting, [])

        self.assertEqual(setting.monitor_status, "panel_down")
        notify.assert_called_once()

    @patch("app.services.ip_monitor.notifications.send_notification")
    @patch("app.services.ip_monitor.node_endpoint.plan_ip_change", return_value=_PANEL_PLAN)
    @patch("app.services.ip_monitor._daily_change_count", return_value=0)
    @patch("app.services.ip_monitor._rotate_with_rollback")
    @patch(
        "app.services.ip_monitor.xiaov2board.get_node_status_from_nodes",
        return_value={"online": True},
    )
    @patch("app.services.ip_monitor.probe_tcp", return_value={"reachable": False, "message": "fail"})
    @patch("app.services.ip_monitor.ls.get_instance")
    @patch("app.services.ip_monitor.get_credential_keys", return_value=("ak", "sk"))
    def test_closed_firewall_port_pauses_rotation_instead_of_burning_ips(
        self, _keys, get_instance, _probe, _node, rotate, _count, plan, notify
    ):
        get_instance.return_value = {
            "state": "running",
            "public_ip": "198.51.100.8",
            "is_static_ip": True,
            "static_ip_name": "sip",
        }
        self.port_open.return_value = False
        db = MagicMock()
        db.query.return_value.filter.return_value.first.side_effect = [
            SimpleNamespace(id=1, username="admin"),
            SimpleNamespace(id=2, user_id=1),
        ]
        setting = self.make_setting()

        ip_monitor._check_one(db, setting, [])

        rotate.assert_not_called()
        plan.assert_not_called()
        self.port_open.assert_called_once_with("ak", "sk", "ap-northeast-1", "node-1", 443)
        self.assertEqual(setting.monitor_status, "needs_confirmation")
        self.assertIn("没有在 Lightsail 防火墙放行", setting.monitor_message)
        notify.assert_called_once()

    @patch("app.services.ip_monitor.notifications.send_notification")
    @patch("app.services.ip_monitor._daily_change_count", return_value=0)
    @patch("app.services.ip_monitor._rotate_with_rollback")
    @patch(
        "app.services.ip_monitor.xiaov2board.get_node_status_from_nodes",
        return_value={"online": True},
    )
    @patch("app.services.ip_monitor.probe_tcp", return_value={"reachable": False, "message": "fail"})
    @patch("app.services.ip_monitor.ls.get_instance")
    @patch("app.services.ip_monitor.get_credential_keys", return_value=("ak", "sk"))
    def test_two_failed_verifications_trip_the_breaker(
        self, _keys, get_instance, _probe, _node, rotate, _count, notify
    ):
        get_instance.return_value = {
            "state": "running",
            "public_ip": "198.51.100.8",
            "is_static_ip": True,
            "static_ip_name": "sip",
        }
        db = MagicMock()
        db.query.return_value.filter.return_value.first.side_effect = [
            SimpleNamespace(id=1, username="admin"),
            SimpleNamespace(id=2, user_id=1),
        ]
        setting = self.make_setting()
        setting.rotation_verify_failures = 2

        ip_monitor._check_one(db, setting, [])

        rotate.assert_not_called()
        self.assertEqual(setting.monitor_status, "needs_confirmation")
        self.assertIn("而非 IP 被封", setting.monitor_message)
        notify.assert_called_once()

    def test_failed_new_ip_verification_is_counted_and_success_resets_it(self):
        lock = MagicMock()
        lock.acquire.return_value = True
        setting = self.make_setting()

        def rotate(probe_result):
            with (
                patch("app.services.ip_monitor.instance_operation_lock", return_value=lock),
                patch(
                    "app.services.ip_monitor.ls.change_static_ip",
                    return_value={
                        "new_ip": "203.0.113.20",
                        "old_static_ip_name": "old-sip",
                        "static_ip_name": "new-sip",
                    },
                ),
                patch("app.services.ip_monitor.probe_tcp", return_value=probe_result),
                patch("app.services.ip_monitor.time.sleep"),
                patch("app.services.ip_monitor.ls.restore_static_ip_change"),
                patch("app.services.ip_monitor.ls.release_static_ip"),
                patch("app.services.ip_monitor.xiaov2board.sync_node_ip"),
                patch("app.services.ip_monitor.instance_cache.invalidate"),
                patch("app.services.ip_monitor.notifications.send_notification"),
            ):
                return ip_monitor._rotate_with_rollback(
                    MagicMock(),
                    setting,
                    SimpleNamespace(id=1, username="admin"),
                    SimpleNamespace(id=2),
                    "ak",
                    "sk",
                    "198.51.100.8",
                    endpoint_plan=_PANEL_PLAN,
                )

        bad = {"reachable": False, "message": "timed out"}
        self.assertFalse(rotate(bad))
        self.assertFalse(rotate(bad))
        self.assertEqual(setting.rotation_verify_failures, 2)
        self.assertTrue(rotate({"reachable": True, "message": "ok"}))
        self.assertEqual(setting.rotation_verify_failures, 0)

    def test_dns_failure_does_not_count_as_a_verification_failure(self):
        lock = MagicMock()
        lock.acquire.return_value = True
        setting = self.make_setting()
        with (
            patch("app.services.ip_monitor.instance_operation_lock", return_value=lock),
            patch(
                "app.services.ip_monitor.ls.change_static_ip",
                return_value={
                    "new_ip": "203.0.113.20",
                    "old_static_ip_name": "old-sip",
                    "static_ip_name": "new-sip",
                },
            ),
            patch("app.services.ip_monitor.probe_tcp", return_value={"reachable": True, "message": "ok"}),
            patch("app.services.ip_monitor.node_endpoint.dnsmgr.update_record", side_effect=RuntimeError("签名错误")),
            patch("app.services.ip_monitor.ls.restore_static_ip_change"),
            patch("app.services.ip_monitor.notifications.send_notification"),
        ):
            ip_monitor._rotate_with_rollback(
                MagicMock(),
                setting,
                SimpleNamespace(id=1, username="admin"),
                SimpleNamespace(id=2),
                "ak",
                "sk",
                "198.51.100.8",
                endpoint_plan=_DNS_PLAN,
            )

        self.assertEqual(setting.rotation_verify_failures, 0)

    @patch("app.services.ip_monitor.time.sleep")
    @patch("app.services.ip_monitor.probe_tcp")
    def test_wait_until_reachable_retries_until_the_port_answers(self, probe, sleep):
        probe.side_effect = [
            {"reachable": False, "message": "timeout"},
            {"reachable": False, "message": "timeout"},
            {"reachable": True, "message": "ok"},
        ]

        result = ip_monitor.wait_until_reachable(
            "203.0.113.4", 443, timeout_seconds=600, interval_seconds=10
        )

        self.assertTrue(result["reachable"])
        self.assertEqual(probe.call_count, 3)
        self.assertEqual(sleep.call_count, 2)

    @patch("app.services.ip_monitor.time.sleep")
    @patch("app.services.ip_monitor.time.monotonic", side_effect=[0, 5, 700])
    @patch("app.services.ip_monitor.probe_tcp", return_value={"reachable": False, "message": "timeout"})
    def test_wait_until_reachable_gives_up_at_the_deadline(self, probe, _clock, _sleep):
        result = ip_monitor.wait_until_reachable("203.0.113.4", 443, timeout_seconds=600)

        self.assertFalse(result["reachable"])


class MonitorRoundSnapshotTest(unittest.TestCase):
    @patch("app.services.ip_monitor._check_one")
    @patch("app.services.ip_monitor.xiaov2board.list_nodes")
    @patch("app.services.ip_monitor.SessionLocal")
    def test_one_panel_snapshot_is_shared_by_all_instances(
        self, session_local, list_nodes, check_one
    ):
        first = SimpleNamespace(
            xiaov2board_node_id=7,
            xiaov2board_node_type="v2node",
            region="ap-northeast-1",
            instance_name="first",
        )
        second = SimpleNamespace(
            xiaov2board_node_id=8,
            xiaov2board_node_type="v2node",
            region="ap-northeast-1",
            instance_name="second",
        )
        snapshot = [
            {"id": 7, "type": "v2node", "available_status": 1},
            {"id": 8, "type": "v2node", "available_status": 1},
        ]
        db = MagicMock()
        db.query.return_value.filter.return_value.all.return_value = [first, second]
        session_local.return_value = db
        list_nodes.return_value = snapshot

        ip_monitor.check_all_monitors()

        list_nodes.assert_called_once_with()
        self.assertEqual(check_one.call_count, 2)
        self.assertIs(check_one.call_args_list[0].args[2], snapshot)
        self.assertIs(check_one.call_args_list[1].args[2], snapshot)
        self.assertEqual(db.commit.call_count, 2)
        db.close.assert_called_once()

    @patch("app.services.ip_monitor.logger.warning")
    @patch("app.services.ip_monitor._check_one")
    @patch(
        "app.services.ip_monitor.xiaov2board.list_nodes",
        side_effect=RuntimeError("panel timeout"),
    )
    @patch("app.services.ip_monitor.SessionLocal")
    def test_snapshot_failure_skips_whole_round_and_preserves_statuses(
        self, session_local, _list_nodes, check_one, warning
    ):
        first = SimpleNamespace(
            xiaov2board_node_id=7,
            xiaov2board_node_type="v2node",
            region="ap-northeast-1",
            instance_name="first",
            monitor_status="healthy",
        )
        second = SimpleNamespace(
            xiaov2board_node_id=8,
            xiaov2board_node_type="v2node",
            region="ap-northeast-1",
            instance_name="second",
            monitor_status="service_down",
        )
        db = MagicMock()
        db.query.return_value.filter.return_value.all.return_value = [first, second]
        session_local.return_value = db

        ip_monitor.check_all_monitors()

        check_one.assert_not_called()
        self.assertEqual(first.monitor_status, "healthy")
        self.assertEqual(second.monitor_status, "service_down")
        db.add.assert_not_called()
        db.commit.assert_not_called()
        warning.assert_called_once()
        self.assertIn("整轮", warning.call_args.args[0])
        db.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
