import unittest
from unittest.mock import MagicMock, patch

from pydantic import ValidationError

from app.schemas import V2NodeCreate, v2node_create_submit_contract
from app.services import xiaov2board


def create_body(**overrides):
    body = {
        "group_id": [1],
        "name": "HY2 range",
        "host": "203.0.113.9",
        "port": "52000-53000",
        "server_port": 52000,
        "protocol": "hysteria2",
        "tls": 1,
        "network": "tcp",
        "disable_sni": 0,
        "zero_rtt_handshake": 0,
        "rate": 1,
        "listen_ip": "0.0.0.0",
        "up_mbps": 0,
        "down_mbps": 0,
        "tls_settings": {"cert_mode": "self", "allow_insecure": "1"},
    }
    body.update(overrides)
    return body


class V2NodePortRangeTest(unittest.TestCase):
    def test_hysteria2_range_passes_schema_and_panel_payload_unchanged(self):
        body = V2NodeCreate(**create_body())
        self.assertEqual(body.port, "52000-53000")
        with (
            patch("app.services.xiaov2board.runtime_config") as runtime_config,
            patch("app.services.xiaov2board._auth", return_value="jwt"),
            patch("app.services.xiaov2board.httpx.Client") as client_cls,
        ):
            runtime_config.return_value = xiaov2board.RuntimeConfig(
                True, "https://panel.example.com", "admin", "a@b.c", "pwd", True, "database"
            )
            client = MagicMock()
            client_cls.return_value.__enter__.return_value = client
            client.post.return_value.json.return_value = {"data": True}
            xiaov2board.create_node(**body.model_dump(exclude_none=True))

        self.assertEqual(client.post.call_args.kwargs["json"]["port"], "52000-53000")

    def test_vless_range_is_rejected(self):
        with self.assertRaisesRegex(ValidationError, "只允许用于 hysteria2 或 tuic"):
            V2NodeCreate(**create_body(protocol="vless", tls=2))

    def test_create_service_rejects_vless_range_before_panel_request(self):
        with patch("app.services.xiaov2board.httpx.Client") as client_cls:
            with self.assertRaisesRegex(
                xiaov2board.Xiaov2boardError,
                "只允许用于 hysteria2 或 tuic",
            ):
                xiaov2board.create_node(
                    **create_body(protocol="vless", tls=2)
                )
        client_cls.assert_not_called()

    def test_invalid_ranges_are_rejected(self):
        for port in ("0-100", "53000-52000", "52000-70000", "1-2-3", "abc"):
            with self.subTest(port=port), self.assertRaises(ValidationError):
                V2NodeCreate(**create_body(port=port))

    def test_schema_contract_includes_panel_flags_and_trusted_proxy(self):
        contract = v2node_create_submit_contract()
        self.assertTrue(
            {"disable_sni", "zero_rtt_handshake", "show"}.issubset(
                contract["binary_fields"]
            )
        )
        self.assertIn("trusted_x_forwarded_for", contract["fields"])


if __name__ == "__main__":
    unittest.main()
