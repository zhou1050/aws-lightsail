import unittest
from unittest.mock import MagicMock, patch

from botocore.exceptions import ClientError

from app.services.lightsail import _release_static_ip_after_delete, _rollback_ip_change


class StaticIpCleanupTest(unittest.TestCase):
    def test_change_ip_rollback_restores_old_address(self):
        client = MagicMock()

        _rollback_ip_change(client, "server-1", "old-ip", "new-ip", True, True)

        self.assertEqual(
            client.method_calls,
            [
                unittest.mock.call.detach_static_ip(staticIpName="new-ip"),
                unittest.mock.call.attach_static_ip(
                    staticIpName="old-ip", instanceName="server-1"
                ),
                unittest.mock.call.release_static_ip(staticIpName="new-ip"),
            ],
        )

    @patch("app.services.lightsail.time.sleep", return_value=None)
    def test_release_waits_until_delete_detaches_address(self, _sleep):
        client = MagicMock()
        attached = ClientError(
            {"Error": {"Code": "InvalidInputException", "Message": "still attached"}},
            "ReleaseStaticIp",
        )
        client.release_static_ip.side_effect = [attached, {}]

        self.assertTrue(_release_static_ip_after_delete(client, "old-ip", timeout=30))
        self.assertEqual(client.release_static_ip.call_count, 2)


if __name__ == "__main__":
    unittest.main()
