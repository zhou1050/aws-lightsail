from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from retention_policy import FRAGMENTS, change, render


class RetentionPolicyTest(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.target = self.root / FRAGMENTS["journal"]

    def test_repeated_apply_and_restore_preserve_previous_config(self):
        self.target.parent.mkdir(parents=True)
        self.target.write_text("[Journal]\nCompress=yes\n")
        self.target.chmod(0o640)
        for _ in range(2):
            self.assertEqual(change(self.root, "journal", "apply", 14), "applied")
        self.assertEqual(self.target.read_text(), render("journal", 14))
        self.assertEqual(change(self.root, "journal", "restore", 14), "restored")
        self.assertEqual(self.target.read_text(), "[Journal]\nCompress=yes\n")
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o640)

    def test_interrupted_write_can_resume_and_restore_absent_file(self):
        from retention_policy import replace

        def fail_target(path, data):
            if path == self.target:
                raise OSError("no space")
            replace(path, data)

        with patch("retention_policy.replace", side_effect=fail_target):
            with self.assertRaises(OSError):
                change(self.root, "journal", "apply", 14)
        self.assertFalse(self.target.exists())
        self.assertEqual(change(self.root, "journal", "apply", 14), "applied")
        self.assertEqual(change(self.root, "journal", "restore", 14), "restored")
        self.assertFalse(self.target.exists())

    def test_drift_is_preserved(self):
        change(self.root, "journal", "apply", 14)
        self.target.write_text("external edit")
        with self.assertRaises(ValueError):
            change(self.root, "journal", "restore", 14)
        self.assertEqual(self.target.read_text(), "external edit")

    def test_logrotate_scope(self):
        target = self.root / FRAGMENTS["logrotate"]
        change(self.root, "logrotate", "apply", 30)
        self.assertIn("/var/log/nodekeeper-maintenance/*.log", target.read_text())
        self.assertIn("rotate 30", target.read_text())
        self.assertEqual(change(self.root, "logrotate", "restore", 30), "restored")
        self.assertFalse(target.exists())
