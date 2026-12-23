import unittest
from unittest.mock import patch

from app.routers import maintenance


class MaintenanceTest(unittest.IsolatedAsyncioTestCase):
    async def test_preflight_reports_values_and_missing_checks_without_raw_output(self):
        values = {
            "clock_sync": (0, "no"), "disk_available": (0, "42"),
            "memory_available": (0, "8000"), "bbr": (0, "bbr"),
            "packages": (0, "fixture-sensitive-output"),
            "journal_bytes": (1, "access denied"), "logrotate_rotations": (0, "4"), "logrotate": (0, "yes"),
        }

        async def read(_, command):
            key = next(name for name, expected in maintenance.CHECKS.items() if expected == command)
            return values[key]

        with patch.object(maintenance.ssh, "read", side_effect=read):
            result = await maintenance.collect(None)
        self.assertTrue(result["disk_low"])
        self.assertFalse(result["clock_sync"])
        self.assertFalse(result["package_audit_clean"])
        self.assertIsNone(result["journal_bytes"])
        self.assertTrue(result["logrotate_readable"])
        self.assertNotIn("fixture-sensitive-output", str(result))

    async def test_one_timeout_preserves_other_results(self):
        async def read(_, command):
            if command == maintenance.CHECKS["clock_sync"]:
                raise TimeoutError
            return 0, "0"

        with patch.object(maintenance.ssh, "read", side_effect=read):
            result = await maintenance.collect(None)
        self.assertIsNone(result["clock_sync"])
        self.assertEqual(result["journal_bytes"], 0)
