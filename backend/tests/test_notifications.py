import unittest
from unittest.mock import MagicMock, patch

from app.services import notifications


class NotificationTest(unittest.TestCase):
    @patch("app.services.notifications.httpx.post")
    @patch("app.services.notifications.runtime_config")
    def test_generic_webhook_payload(self, runtime_config, post):
        runtime_config.return_value = notifications.RuntimeNotificationConfig(
            provider="generic", webhook_url="https://hooks.example.com/example"
        )
        post.return_value = MagicMock()

        sent = notifications.send_notification(
            "node_down", "节点异常", "东京节点离线", {"node_id": 3}
        )

        self.assertTrue(sent)
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["event"], "node_down")
        self.assertEqual(payload["details"], {"node_id": 3})
        self.assertNotIn("webhook_url", payload)

    @patch("app.services.notifications.runtime_config", return_value=None)
    def test_disabled_notification_is_quiet(self, _runtime_config):
        self.assertFalse(notifications.send_notification("test", "标题", "内容"))


if __name__ == "__main__":
    unittest.main()
