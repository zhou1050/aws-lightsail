import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services import entry_points, ip_monitor, sni_library
from app.routers import entries


class EntryProbeTest(unittest.TestCase):
    @patch("app.services.entry_points.socket.create_connection")
    @patch(
        "app.services.probe_address.sni_library.resolve_public_addresses",
        side_effect=sni_library.SniLibraryError("dns failed"),
    )
    def test_dns_failure_stops_before_tcp(self, _resolve, connect):
        result = entry_points.probe_target("missing.example", 443, timeout=1)
        connect.assert_not_called()

        self.assertFalse(result["reachable"])
        self.assertFalse(result["dns_ok"])
        self.assertIn("无法解析", result["message"])

    @patch("app.services.entry_points.probe_target")
    def test_probe_entry_updates_status_and_writes_two_logs(self, probe):
        now = datetime.now(timezone.utc)
        probe.return_value = {
            "reachable": True,
            "dns_ok": True,
            "dns_summary": "DNS entry.example -> 203.0.113.1",
            "message": "TCP entry.example:443 可达",
            "checked_at": now,
        }
        row = SimpleNamespace(id=3, host="entry.example", service_port=443, probe_port=None)
        db = MagicMock()

        entry_points.probe_entry(db, row)

        self.assertEqual(row.status, "healthy")
        self.assertEqual(row.last_probe_at, now)
        self.assertEqual(db.add.call_count, 3)  # DNS log、TCP log、入口状态


class EntryFailoverTest(unittest.TestCase):
    @patch("app.services.ip_monitor.notifications.send_notification")
    @patch("app.services.ip_monitor.xiaov2board.sync_node_ip")
    @patch(
        "app.services.ip_monitor.probe_tcp",
        return_value={"reachable": True, "message": "TCP backup:8443 可达"},
    )
    @patch("app.services.ip_monitor._daily_entry_failover_count", return_value=0)
    def test_healthy_backup_syncs_host_and_port_without_aws_count(
        self, _count, _probe, sync, _notify
    ):
        current = SimpleNamespace(id=1, name="当前", host="old", service_port=443)
        backup = SimpleNamespace(
            id=2,
            name="备用",
            host="backup.example",
            service_port=8443,
            probe_port=None,
            last_probe_at=None,
            status="healthy",
        )
        setting = SimpleNamespace(
            user_id=1,
            region="ap-east-1",
            instance_name="node-1",
            xiaov2board_node_type="trojan",
            xiaov2board_node_id=9,
            entry_last_failover_at=None,
            entry_failover_cooldown_minutes=10,
            entry_failover_max_changes_per_day=12,
            active_entry_id=1,
            monitor_status="blocked",
            monitor_failures=3,
            monitor_message=None,
        )
        db = MagicMock()
        db.query.return_value.filter.return_value.order_by.return_value.all.return_value = [backup]

        changed = ip_monitor._try_entry_failover(
            db, setting, current, datetime.now(timezone.utc)
        )

        self.assertTrue(changed)
        sync.assert_called_once_with("trojan", 9, "backup.example", 8443)
        self.assertEqual(setting.active_entry_id, 2)
        self.assertEqual(setting.monitor_status, "healthy")

    @patch("app.services.ip_monitor.notifications.send_notification")
    @patch(
        "app.services.ip_monitor.xiaov2board.sync_node_ip",
        side_effect=RuntimeError("panel unavailable"),
    )
    @patch(
        "app.services.ip_monitor.probe_tcp",
        return_value={"reachable": True, "message": "TCP backup:8443 可达"},
    )
    @patch("app.services.ip_monitor._daily_entry_failover_count", return_value=0)
    def test_reachable_backup_sync_failure_blocks_aws_fallback(
        self, _count, _probe, _sync, notify
    ):
        current = SimpleNamespace(id=1, name="当前", host="old", service_port=443)
        backup = SimpleNamespace(
            id=2,
            name="备用",
            host="backup.example",
            service_port=8443,
            probe_port=None,
            last_probe_at=None,
            status="healthy",
        )
        setting = SimpleNamespace(
            user_id=1,
            region="ap-east-1",
            instance_name="node-1",
            xiaov2board_node_type="trojan",
            xiaov2board_node_id=9,
            entry_last_failover_at=None,
            entry_failover_cooldown_minutes=10,
            entry_failover_max_changes_per_day=12,
            active_entry_id=1,
            monitor_status="signal_mismatch",
            monitor_failures=3,
            monitor_message=None,
        )
        db = MagicMock()
        db.query.return_value.filter.return_value.order_by.return_value.all.return_value = [backup]

        changed = ip_monitor._try_entry_failover(
            db, setting, current, datetime.now(timezone.utc)
        )

        self.assertFalse(changed)
        self.assertEqual(setting.monitor_status, "error")
        self.assertIn("不触发 AWS", setting.monitor_message)
        self.assertEqual(setting.active_entry_id, current.id)
        notify.assert_not_called()


class DnsEntryBindingTest(unittest.TestCase):
    @patch("app.routers.entries.dnsmgr.resolve_binding")
    def test_dns_mode_uses_selected_record_host_instead_of_manual_host(self, resolve):
        resolve.return_value = {"host": "edge.example.com"}

        values = entries._prepare_entry_values(
            {
                "management_mode": "dns",
                "dnsmgr_domain_id": 3,
                "dnsmgr_record_id": "record-7",
                "host": "untrusted.example",
            }
        )

        self.assertEqual(values["host"], "edge.example.com")
        self.assertEqual(values["dnsmgr_record_id"], "record-7")
        resolve.assert_called_once_with(3, "record-7")


if __name__ == "__main__":
    unittest.main()
