"""server_port update protection must compare port numbers, not Python types.

面板将端口字段读回为字符串或数字都属于真实兼容场景，比较必须基于端口数值语义。
Observed on the live panel (2026-09-15, templates #34-#36): `port` is read back as
a string ('443', '52000-53000') while `server_port` is read back as an int (443).
Because the same family of fields comes back in both shapes, the protection must
treat 52000 and "52000" as the same listener and still refuse a real change.
"""

import unittest
from unittest.mock import MagicMock, patch

from app.services import xiaov2board

PROTECTION = "server_port 必须与面板读回的原值一致"


def _config():
    return xiaov2board.RuntimeConfig(
        True, "https://panel.example.com", "admin", "a@b.c", "pwd", True, "database"
    )


def _hy2_node(**overrides):
    node = {
        "id": 36,
        "type": "v2node",
        "group_id": [1],
        "name": "HY2-template",
        "host": "0.0.0.0",
        "port": "52000-53000",
        "server_port": 52000,
        "protocol": "hysteria2",
        "tls": 1,
        "network": "tcp",
        "listen_ip": "0.0.0.0",
        "disable_sni": 0,
        "zero_rtt_handshake": 0,
        "rate": 1,
        "up_mbps": 0,
        "down_mbps": 0,
        "tls_settings": {"cert_mode": "http", "allow_insecure": "0"},
        "tags": ["template"],
        "show": 0,
    }
    node.update(overrides)
    return node


@patch("app.services.xiaov2board.runtime_config", side_effect=lambda: _config())
@patch("app.services.xiaov2board._auth", return_value="jwt")
@patch("app.services.xiaov2board._nodes")
@patch("app.services.xiaov2board.httpx.Client")
class UpdateServerPortSemanticsTest(unittest.TestCase):
    def _client(self, client_cls):
        client = MagicMock()
        # The panel confirms a save with {"data": true}; _save_node refuses anything else.
        client.post.return_value.json.return_value = {"data": True}
        client_cls.return_value.__enter__.return_value = client
        return client

    def test_panel_string_and_submitted_int_are_the_same_listener(
        self, client_cls, nodes, _auth, _config_patch
    ):
        nodes.return_value = [_hy2_node(server_port="52000")]
        client = self._client(client_cls)

        xiaov2board.update_node(36, port="52000-53000", server_port=52000)

        posted = client.post.call_args.kwargs["json"]
        # The save echoes the panel's raw value and type, never the caller's copy.
        self.assertEqual(posted["server_port"], "52000")
        self.assertIsInstance(posted["server_port"], str)

    def test_panel_int_and_submitted_string_are_the_same_listener(
        self, client_cls, nodes, _auth, _config_patch
    ):
        nodes.return_value = [_hy2_node(server_port=52000)]
        client = self._client(client_cls)

        xiaov2board.update_node(36, port="52000-53000", server_port="52000")

        posted = client.post.call_args.kwargs["json"]
        self.assertEqual(posted["server_port"], 52000)
        self.assertIsInstance(posted["server_port"], int)

    def test_real_numeric_change_is_still_refused(
        self, client_cls, nodes, _auth, _config_patch
    ):
        nodes.return_value = [_hy2_node(server_port=52000)]
        client = self._client(client_cls)

        with self.assertRaisesRegex(xiaov2board.Xiaov2boardError, PROTECTION):
            xiaov2board.update_node(36, server_port=52001)
        client.post.assert_not_called()

    def test_template_36_live_shape_refuses_changing_443_to_52000(
        self, client_cls, nodes, _auth, _config_patch
    ):
        # Live #36 reads server_port=443 (int); the page tried 52000. That is a real
        # change, not a type mismatch, and must keep being refused.
        nodes.return_value = [_hy2_node(server_port=443)]
        client = self._client(client_cls)

        with self.assertRaisesRegex(xiaov2board.Xiaov2boardError, PROTECTION):
            xiaov2board.update_node(36, port="52000-53000", server_port=52000)
        client.post.assert_not_called()

    def test_final_payload_uses_panel_raw_value_when_not_submitted(
        self, client_cls, nodes, _auth, _config_patch
    ):
        nodes.return_value = [_hy2_node(server_port="52000")]
        client = self._client(client_cls)

        xiaov2board.update_node(36, name="renamed")

        self.assertEqual(client.post.call_args.kwargs["json"]["server_port"], "52000")

    def test_malformed_panel_server_port_is_reported_not_repaired(
        self, client_cls, nodes, _auth, _config_patch
    ):
        for stored in (None, "", "52000-53000", "abc", 0, 70000, True):
            with self.subTest(stored=stored):
                nodes.return_value = [_hy2_node(server_port=stored)]
                client = self._client(client_cls)
                with self.assertRaisesRegex(
                    xiaov2board.Xiaov2boardError, "面板读回的 v2node#36 server_port"
                ):
                    xiaov2board.update_node(36, server_port=52000)
                client.post.assert_not_called()

    def test_malformed_submitted_server_port_is_rejected(
        self, client_cls, nodes, _auth, _config_patch
    ):
        nodes.return_value = [_hy2_node(server_port=52000)]
        client = self._client(client_cls)
        for submitted in ("52000-53000", "abc", "", True):
            with self.subTest(submitted=submitted):
                with self.assertRaises(xiaov2board.Xiaov2boardError):
                    xiaov2board.update_node(36, server_port=submitted)
        client.post.assert_not_called()


@patch("app.services.xiaov2board.runtime_config", side_effect=lambda: _config())
@patch("app.services.xiaov2board._auth", return_value="jwt")
@patch("app.services.xiaov2board._save_node", return_value=True)
@patch("app.services.xiaov2board.httpx.Client")
class CreateServerPortTest(unittest.TestCase):
    def _fields(self, **overrides):
        fields = {k: v for k, v in _hy2_node().items() if k not in {"id", "type", "tags", "show"}}
        fields.update(overrides)
        return fields

    def test_new_template_may_choose_its_server_port(
        self, _client_cls, save_node, _auth, _config_patch
    ):
        xiaov2board.create_template(**self._fields(name="HY2-hop", server_port=52000))

        payload = save_node.call_args.args[4]
        self.assertEqual(payload["server_port"], 52000)
        self.assertIn("template", payload["tags"])

    def test_new_node_accepts_numeric_string_server_port(
        self, _client_cls, save_node, _auth, _config_patch
    ):
        xiaov2board.create_node(**self._fields(name="HY2-node", server_port="52000"))

        self.assertEqual(save_node.call_args.args[4]["server_port"], 52000)

    def test_vless_port_range_is_still_rejected(
        self, _client_cls, save_node, _auth, _config_patch
    ):
        with self.assertRaisesRegex(
            xiaov2board.Xiaov2boardError, "客户端端口范围只允许用于 hysteria2 或 tuic"
        ):
            xiaov2board.create_node(
                **self._fields(protocol="vless", tls=2, port="52000-53000", server_port=52000)
            )
        save_node.assert_not_called()


class PortHoppingCoverageTest(unittest.TestCase):
    """A hopping range need not cover server_port; auto-deploy redirects the range to it."""

    def _profile(self, **overrides):
        node = _hy2_node(
            host="hy2.example.com",
            tls_settings={"cert_mode": "http", "server_name": "hy2.example.com"},
        )
        node.update(overrides)
        return xiaov2board.validate_auto_deploy_template(node)

    def test_hy2_range_covering_server_port_passes(self):
        profile = self._profile(port="52000-53000", server_port=52000)
        self.assertEqual(profile["listen_port"], 52000)
        self.assertEqual(profile["transport"], "udp")
        self.assertEqual(profile["port_hopping"], [(52000, 53000)])

    def test_hy2_range_not_covering_server_port_redirects_to_listener(self):
        profile = self._profile(port="52000-53000", server_port=443)
        self.assertEqual(profile["listen_port"], 443)
        self.assertEqual(profile["transport"], "udp")
        self.assertEqual(profile["port_hopping"], [(52000, 53000)])


if __name__ == "__main__":
    unittest.main()
