import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services.collector import _maybe_send_traffic_warning


class TrafficAlertTest(unittest.TestCase):
    def setUp(self):
        self.db = MagicMock()
        self.user = SimpleNamespace(id=1)
        self.cred = SimpleNamespace(id=2)
        self.setting = SimpleNamespace(
            traffic_alert_year_month=None,
            traffic_alert_level=0,
        )
        self.args = (
            self.db,
            self.user,
            self.cred,
            self.setting,
            "ap-northeast-1",
            "tokyo-node",
        )

    @patch("app.services.collector.notifications.send_notification", return_value=True)
    def test_79_percent_is_quiet_and_80_percent_only_sends_once(self, send_notification):
        _maybe_send_traffic_warning(*self.args, "2099-01", 79.0, 100.0, True)
        send_notification.assert_not_called()

        _maybe_send_traffic_warning(*self.args, "2099-01", 80.01, 100.0, True)
        send_notification.assert_called_once()
        self.assertEqual(self.setting.traffic_alert_level, 80)

        _maybe_send_traffic_warning(*self.args, "2099-01", 90.0, 100.0, True)
        send_notification.assert_called_once()

    @patch("app.services.collector.notifications.send_notification", return_value=True)
    def test_95_percent_sends_higher_alert_after_80_percent(self, send_notification):
        _maybe_send_traffic_warning(*self.args, "2099-01", 80.01, 100.0, True)
        _maybe_send_traffic_warning(*self.args, "2099-01", 95.01, 100.0, True)

        self.assertEqual(send_notification.call_count, 2)
        self.assertEqual(self.setting.traffic_alert_level, 95)
        self.assertIn("95%", send_notification.call_args.args[1])

    @patch("app.services.collector.notifications.send_notification", return_value=True)
    def test_new_month_resets_level_and_allows_alert_again(self, send_notification):
        _maybe_send_traffic_warning(*self.args, "2099-01", 80.01, 100.0, True)
        _maybe_send_traffic_warning(*self.args, "2099-02", 80.01, 100.0, True)

        self.assertEqual(send_notification.call_count, 2)
        self.assertEqual(self.setting.traffic_alert_year_month, "2099-02")
        self.assertEqual(self.setting.traffic_alert_level, 80)

    @patch("app.services.collector.notifications.send_notification", return_value=True)
    def test_missing_limit_does_not_send(self, send_notification):
        _maybe_send_traffic_warning(*self.args, "2099-01", 1000.0, None, True)

        send_notification.assert_not_called()
        self.assertIsNone(self.setting.traffic_alert_year_month)
        self.assertEqual(self.setting.traffic_alert_level, 0)

    @patch("app.services.collector.notifications.send_notification", return_value=True)
    def test_alert_is_independent_of_auto_stop(self, send_notification):
        _maybe_send_traffic_warning(*self.args, "2099-01", 80.01, 100.0, False)

        send_notification.assert_called_once()
        event, title, message, details = send_notification.call_args.args
        self.assertEqual(event, "traffic_warning")
        self.assertIn("预警", title)
        self.assertIn("自动关机未开启", message)
        self.assertFalse(details["auto_stop"])


if __name__ == "__main__":
    unittest.main()
