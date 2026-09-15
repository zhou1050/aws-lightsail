import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services import entry_points, ip_monitor, probe_address, sni_library


class ResolveProbeIpTest(unittest.TestCase):
    @patch.object(probe_address.sni_library, "resolve_public_addresses")
    def test_literal_ip_never_queries_dns(self, resolve):
        self.assertEqual(probe_address.resolve_probe_ip(" 203.0.113.10 "), ("203.0.113.10", None))
        self.assertEqual(probe_address.resolve_probe_ip("[2001:db8::1]"), ("2001:db8::1", None))
        resolve.assert_not_called()

    @patch.object(probe_address.sni_library, "resolve_public_addresses")
    def test_domain_uses_public_dns_and_prefers_ipv4(self, resolve):
        resolve.return_value = ["2001:db8::9", "203.0.113.9", "203.0.113.10"]
        ip, summary = probe_address.resolve_probe_ip("hk1.example.com.")
        resolve.assert_called_once_with("hk1.example.com")
        self.assertEqual(ip, "203.0.113.9")
        self.assertIn("公共 DNS hk1.example.com", summary)

    @patch.object(probe_address.sni_library, "resolve_public_addresses")
    def test_public_dns_failure_raises_probe_address_error(self, resolve):
        resolve.side_effect = sni_library.SniLibraryError("公共 DNS 解析失败")
        with self.assertRaises(probe_address.ProbeAddressError):
            probe_address.resolve_probe_ip("hk1.example.com")


class ProbeTcpUsesIpTest(unittest.TestCase):
    @patch("app.services.ip_monitor.socket.create_connection")
    @patch.object(probe_address.sni_library, "resolve_public_addresses", return_value=["203.0.113.9"])
    def test_domain_probe_connects_to_resolved_ip_not_domain(self, _resolve, connect):
        connect.return_value.__enter__.return_value = MagicMock()
        result = ip_monitor.probe_tcp("hk1.example.com", 443, timeout=1)
        connect.assert_called_once_with(("203.0.113.9", 443), timeout=1)
        self.assertTrue(result["reachable"])
        self.assertEqual(result["ip"], "203.0.113.9")
        self.assertIn("hk1.example.com(203.0.113.9)", result["message"])

    @patch("app.services.ip_monitor.socket.create_connection")
    @patch.object(probe_address.sni_library, "resolve_public_addresses")
    def test_dns_failure_is_inconclusive_and_never_connects(self, resolve, connect):
        resolve.side_effect = sni_library.SniLibraryError("timeout")
        result = ip_monitor.probe_tcp("hk1.example.com", 443, timeout=1)
        connect.assert_not_called()
        self.assertFalse(result["reachable"])
        self.assertTrue(result["inconclusive"])
        self.assertIn("本轮不计入探测失败", result["message"])

    @patch("app.services.entry_points.socket.create_connection")
    @patch.object(probe_address.sni_library, "resolve_public_addresses", return_value=["203.0.113.9"])
    def test_entry_probe_target_connects_to_resolved_ip(self, _resolve, connect):
        connect.return_value.__enter__.return_value = MagicMock()
        result = entry_points.probe_target("entry.example.com", 8443, timeout=1)
        connect.assert_called_once_with(("203.0.113.9", 8443), timeout=1)
        self.assertTrue(result["dns_ok"])
        self.assertIn("公共 DNS entry.example.com -> 203.0.113.9", result["dns_summary"])


def _setting(**overrides):
    values = dict(
        id=10, user_id=1, credential_id=2, region="ap-northeast-1", instance_name="node",
        monitor_enabled=True, monitor_status="healthy", monitor_last_checked_at=None,
        monitor_port=443, monitor_failures=2, monitor_failure_threshold=3, monitor_message=None,
        auto_change_ip=True, xiaov2board_node_id=7, xiaov2board_node_type="v2node",
        monitor_last_change_at=None, monitor_cooldown_minutes=360, active_entry_id=5,
        entry_last_failover_at=None, entry_failover_cooldown_minutes=10,
        entry_failover_max_changes_per_day=12,
    )
    values.update(overrides)
    return SimpleNamespace(**values)


class InconclusiveMonitorTest(unittest.TestCase):
    @patch("app.services.ip_monitor._rotate_with_rollback")
    @patch("app.services.ip_monitor._try_entry_failover")
    @patch("app.services.ip_monitor.add_entry_log")
    @patch("app.services.ip_monitor.probe_tcp")
    @patch("app.services.ip_monitor.ls.get_instance")
    @patch("app.services.ip_monitor.get_credential_keys", return_value=("ak", "sk"))
    def test_dns_failure_keeps_failure_count_and_never_rotates(
        self, _keys, get_instance, probe, add_log, failover, rotate
    ):
        get_instance.return_value = {"state": "running", "public_ip": "198.51.100.8",
                                     "is_static_ip": True, "static_ip_name": "sip"}
        probe.return_value = {"reachable": False, "inconclusive": True, "message": "公共 DNS 解析失败，本轮不计入探测失败"}
        entry = SimpleNamespace(id=5, host="hk1.example.com", probe_port=None, service_port=443,
                                management_mode="dns", status="healthy", last_probe_at=None)
        db = MagicMock()
        user = SimpleNamespace(id=1, username="admin")
        credential = SimpleNamespace(id=2, user_id=1)
        db.query.return_value.filter.return_value.first.side_effect = [user, credential, entry]
        setting = _setting()
        nodes = [{"id": 7, "type": "v2node", "protocol": "vless", "available_status": 1}]

        ip_monitor._check_one_impl(db, setting, nodes)

        self.assertEqual(setting.monitor_status, "probe_unknown")
        self.assertEqual(setting.monitor_failures, 2)
        self.assertEqual(entry.status, "healthy")
        failover.assert_not_called()
        rotate.assert_not_called()
        add_log.assert_called_once()


if __name__ == "__main__":
    unittest.main()
