import unittest
from unittest.mock import MagicMock, patch

from botocore.exceptions import ClientError

from app.services.lightsail import (
    _release_static_ip_after_delete,
    _rollback_ip_change,
    change_static_ip,
)


class StaticIpCleanupTest(unittest.TestCase):
    @patch("app.services.lightsail.time.sleep", return_value=None)
    @patch("app.services.lightsail.make_client")
    def test_two_phase_change_retains_old_address(self, make_client, _sleep):
        client = make_client.return_value
        client.get_instance.side_effect = [
            {"instance": {"state": {"name": "running"}, "publicIpAddress": "198.51.100.1"}},
            {"instance": {"publicIpAddress": "203.0.113.2"}},
        ]
        client.get_static_ips.return_value = {
            "staticIps": [
                {"name": "old-ip", "isAttached": True, "attachedTo": "server-1"}
            ]
        }

        result = change_static_ip("ak", "sk", "ap-east-1", "server-1", release_old=False)

        self.assertEqual(result["old_static_ip_name"], "old-ip")
        client.release_static_ip.assert_not_called()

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
