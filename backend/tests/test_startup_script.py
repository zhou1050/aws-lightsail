import base64
import re
import unittest

from app.services.lightsail import LightsailError, build_instance_user_data


class StartupScriptTest(unittest.TestCase):
    def test_linux_once_combines_password_and_custom_script(self):
        result = build_instance_user_data(
            "safe-password-123",
            "#!/bin/bash\necho ready > /tmp/ready",
            "once",
            platform="LINUX_UNIX",
        )
        self.assertTrue(result.startswith("#!/bin/bash"))
        self.assertIn("chpasswd", result)
        self.assertIn("echo ready > /tmp/ready", result)

    def test_linux_every_boot_installs_systemd_service(self):
        result = build_instance_user_data(
            None,
            "echo booted >> /var/log/custom-boot.log",
            "every_boot",
            platform="LINUX_UNIX",
        )
        self.assertIn("lightsail-custom-boot.service", result)
        encoded = re.search(r"printf '%s' '([^']+)' \| base64 -d", result).group(1)
        self.assertEqual(
            base64.b64decode(encoded).decode(),
            "echo booted >> /var/log/custom-boot.log\n",
        )

    def test_windows_rejects_every_boot_mode(self):
        with self.assertRaises(LightsailError):
            build_instance_user_data(
                None,
                "Write-Output ready",
                "every_boot",
                platform="WINDOWS",
            )


if __name__ == "__main__":
    unittest.main()
