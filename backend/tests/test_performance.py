import unittest
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch
from app.services import performance, lightsail

class PerformanceTest(unittest.TestCase):
    def test_statistics_and_units_preserve_missing_points(self):
        ts = datetime(2026, 12, 6, tzinfo=timezone.utc)
        def fetch(**kwargs):
            self.assertEqual(kwargs["period"], 300)
            if kwargs["metricName"] == "CPUUtilization":
                self.assertEqual((kwargs["unit"], kwargs["statistics"]), ("Percent", ["Average"]))
                return {"metricData": [{"timestamp": ts, "average": 12.5}]}
            self.assertEqual((kwargs["unit"], kwargs["statistics"]), ("Bytes", ["Sum"]))
            if kwargs["metricName"] == "DiskReadBytes": raise RuntimeError("secret")
            return {"metricData": []}
        client = MagicMock();client.get_instance_metric_data.side_effect = fetch
        with patch.object(performance.ls, "make_client", return_value=client):
            result = performance.series("ak", "sk", "r", "n", ts, ts, 300)
        self.assertEqual(result["points"], [{"timestamp": ts, "cpu_percent": 12.5}])
        self.assertIn("disk_read_bytes", result["errors"])
        self.assertNotIn("secret", str(result))

    def test_hardware_is_taken_from_actual_instance_response(self):
        client = MagicMock()
        client.get_instance.return_value = {"instance": {"name": "n", "hardware": {"cpuCount": 2, "ramSizeInGb": .5, "disks": [{"name": "root", "sizeInGb": 20, "isSystemDisk": True}]}}}
        client.get_static_ips.return_value = {}
        with patch.object(lightsail, "make_client", return_value=client):
            result = lightsail.get_instance("ak", "sk", "r", "n")
        self.assertEqual(result["cpu_count"], 2)
        self.assertEqual(result["ram_size_gb"], .5)
        self.assertEqual(result["disks"], [{"name": "root", "size_gb": 20, "is_system": True}])


    def test_region_list_preserves_actual_cpu_and_fractional_ram(self):
        client = MagicMock()
        client.get_instances.return_value = {"instances": [
            {"name": "small", "hardware": {"cpuCount": 2, "ramSizeInGb": .5}},
            {"name": "unknown"},
        ]}
        client.get_static_ips.return_value = {}
        with patch.object(lightsail, "make_client", return_value=client):
            rows = lightsail.list_instances_in_region("ak", "sk", "r")
        self.assertEqual((rows[0]["cpu_count"], rows[0]["ram_size_gb"]), (2, .5))
        self.assertIsNone(rows[1]["cpu_count"])
        self.assertIsNone(rows[1]["ram_size_gb"])
