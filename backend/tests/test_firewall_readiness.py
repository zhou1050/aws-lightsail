import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.routers import instances
from app.schemas import InstanceCreate
from app.services import lightsail as ls

# Shapes below are what Lightsail really returned for the bound instances: a protocol
# "all" rule reads back as "-1", and a fresh instance only has tcp 22 and 80.
ALL_OPEN = [
    {"protocol": "-1", "fromPort": 0, "toPort": 65535, "state": "open", "cidrs": ["0.0.0.0/0"]},
]
DEFAULT_ONLY = [
    {"protocol": "tcp", "fromPort": 80, "toPort": 80, "state": "open", "cidrs": ["0.0.0.0/0"]},
    {"protocol": "tcp", "fromPort": 22, "toPort": 22, "state": "open", "cidrs": ["0.0.0.0/0"]},
]


class PortStatesCoverTest(unittest.TestCase):
    def test_all_protocol_rule_is_read_back_as_minus_one_and_covers_443(self):
        self.assertTrue(ls.port_states_cover(ALL_OPEN, 443))
        self.assertTrue(
            ls.port_states_cover([{**ALL_OPEN[0], "protocol": "all"}], 443)
        )

    def test_fresh_instance_defaults_do_not_cover_443(self):
        self.assertFalse(ls.port_states_cover(DEFAULT_ONLY, 443))
        self.assertTrue(ls.port_states_cover(DEFAULT_ONLY, 80))

    def test_udp_or_closed_rules_do_not_count_for_tcp(self):
        udp = [{"protocol": "udp", "fromPort": 443, "toPort": 443, "state": "open"}]
        closed = [{"protocol": "tcp", "fromPort": 443, "toPort": 443, "state": "closed"}]
        self.assertFalse(ls.port_states_cover(udp, 443))
        self.assertFalse(ls.port_states_cover(closed, 443))
        self.assertTrue(ls.port_states_cover(udp, 443, protocol="udp"))

    def test_range_rule_covers_ports_inside_it(self):
        rule = [{"protocol": "tcp", "fromPort": 50000, "toPort": 53000, "state": "open"}]
        self.assertTrue(ls.port_states_cover(rule, 52000))
        self.assertFalse(ls.port_states_cover(rule, 443))


class WaitInstanceRunningTest(unittest.TestCase):
    def _client(self, states):
        client = MagicMock()
        client.get_instance.side_effect = [
            {"instance": {"state": {"name": name}}} for name in states
        ]
        return client

    @patch("app.services.lightsail.time.sleep")
    def test_unknown_is_not_ready_only_running_is(self, sleep):
        # The incident: "unknown" used to be accepted, then AWS refused the firewall call.
        client = self._client(["pending", "unknown", "running"])

        self.assertTrue(ls._wait_instance_running(client, "node", timeout=240))
        self.assertEqual(client.get_instance.call_count, 3)
        self.assertEqual(sleep.call_count, 2)

    @patch("app.services.lightsail.time.sleep")
    @patch("app.services.lightsail.time.time", side_effect=[0, 1, 300])
    def test_timeout_returns_false_instead_of_raising(self, _clock, _sleep):
        client = self._client(["unknown"])

        self.assertFalse(ls._wait_instance_running(client, "node", timeout=240))


class OpenPortsWithRetryTest(unittest.TestCase):
    UNKNOWN_STATE = RuntimeError(
        "Cannot change ports on Instance US because it is in an unknown state"
    )

    def _client(self, put_effects, states):
        client = MagicMock()
        client.put_instance_public_ports.side_effect = put_effects
        client.get_instance_port_states.return_value = {"portStates": states}
        return client

    @patch("app.services.lightsail.time.sleep")
    def test_transient_unknown_state_is_retried_until_it_sticks(self, sleep):
        client = self._client([self.UNKNOWN_STATE, self.UNKNOWN_STATE, None], ALL_OPEN)

        self.assertIsNone(ls._open_ports_with_retry(client, "US"))
        self.assertEqual(client.put_instance_public_ports.call_count, 3)
        self.assertEqual(sleep.call_count, 2)

    @patch("app.services.lightsail.time.sleep")
    def test_gives_up_with_the_last_error_after_all_attempts(self, sleep):
        client = self._client([self.UNKNOWN_STATE] * ls.FIREWALL_RETRY_ATTEMPTS, ALL_OPEN)

        error = ls._open_ports_with_retry(client, "US")

        self.assertIn("unknown state", error)
        self.assertEqual(
            client.put_instance_public_ports.call_count, ls.FIREWALL_RETRY_ATTEMPTS
        )

    @patch("app.services.lightsail.time.sleep")
    def test_a_successful_call_that_left_443_closed_is_still_a_failure(self, _sleep):
        client = self._client([None] * ls.FIREWALL_RETRY_ATTEMPTS, DEFAULT_ONLY)

        error = ls._open_ports_with_retry(client, "US")

        self.assertIn("不包含 TCP 443", error)


class CreateInstanceFirewallResultTest(unittest.TestCase):
    def _create(self, firewall_error):
        client = MagicMock()
        with (
            patch.object(ls, "make_client", return_value=client),
            patch.object(ls, "_wait_instance_running", return_value=True) as wait,
            patch.object(ls, "_open_ports_with_retry", return_value=firewall_error) as opener,
        ):
            result = ls.create_instance(
                "ak",
                "sk",
                "us-west-2",
                "US",
                "debian_13",
                "nano_3_0",
                availability_zone="us-west-2a",
                allocate_static_ip=True,
            )
        return result, wait, opener

    def test_success_reports_firewall_ok(self):
        result, wait, opener = self._create(None)

        self.assertTrue(result["firewall_ok"])
        self.assertIsNone(result["firewall_error"])
        wait.assert_called_once()
        opener.assert_called_once()

    def test_failure_is_reported_not_swallowed(self):
        result, _wait, _opener = self._create("Cannot change ports ... unknown state")

        self.assertFalse(result["firewall_ok"])
        self.assertIn("防火墙放行失败", result["message"])
        self.assertIn("端口未开放", result["message"])

    def test_not_asking_for_open_ports_is_not_a_failure(self):
        client = MagicMock()
        with (
            patch.object(ls, "make_client", return_value=client),
            patch.object(ls, "_wait_instance_running", return_value=True),
            patch.object(ls, "_open_ports_with_retry") as opener,
        ):
            result = ls.create_instance(
                "ak", "sk", "us-west-2", "US", "debian_13", "nano_3_0",
                availability_zone="us-west-2a", allocate_static_ip=False, open_all_ports=False,
            )

        opener.assert_not_called()
        self.assertTrue(result["firewall_ok"])


class CreateRouteFirewallTest(unittest.IsolatedAsyncioTestCase):
    async def test_closed_firewall_records_error_and_skips_node_binding(self):
        request = InstanceCreate(
            region="us-west-2",
            instance_name="US",
            blueprint_id="debian_13",
            bundle_id="nano_3_0",
            credential_id=2,
            monitor_enabled=True,
            xiaov2board_node_id=6,
            xiaov2board_node_type="v2node",
        )
        setting = SimpleNamespace()
        db = MagicMock()
        db.get.return_value = None
        lock = MagicMock()
        lock.acquire.return_value = True
        with (
            patch.object(instances, "_keys", return_value=("ak", "sk", SimpleNamespace(id=2, account_label="t"))),
            patch.object(instances, "_validate_unique_node_binding", return_value=None),
            patch.object(instances, "instance_operation_lock", return_value=lock),
            patch.object(instances, "get_setting", return_value=setting),
            patch.object(instances.instance_cache, "drop"),
            patch.object(instances, "_bind_node_to_new_instance") as bind,
            patch.object(instances, "_log") as log,
            patch.object(
                instances.ls,
                "create_instance",
                return_value={
                    "name": "US",
                    "region": "us-west-2",
                    "static_ip_name": "US-sip",
                    "message": "实例创建请求已提交",
                    "firewall_ok": False,
                    "firewall_error": "unknown state",
                },
            ),
        ):
            result = await instances.create_instance(
                request,
                user=SimpleNamespace(id=1, is_admin=True, auto_stop_on_limit_default=False),
                db=db,
            )

        bind.assert_not_called()
        self.assertFalse(result.firewall_ok)
        self.assertEqual(setting.monitor_status, "error")
        self.assertIn("防火墙未放行", setting.monitor_message)
        self.assertIn("已跳过面板节点绑定", result.message)
        self.assertEqual(log.call_args.args[5], "error")


if __name__ == "__main__":
    unittest.main()
