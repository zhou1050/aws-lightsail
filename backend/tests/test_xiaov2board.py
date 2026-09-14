import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx

from app.services import xiaov2board


class Xiaov2boardTest(unittest.TestCase):
    def test_http_status_error_includes_laravel_validation_details(self):
        request = httpx.Request("POST", "https://panel.example.com/server/v2node/save")
        response = httpx.Response(
            422,
            request=request,
            json={
                "message": "The given data was invalid.",
                "errors": {"network_settings.mode": ["不支持该传输模式"]},
            },
        )
        error = httpx.HTTPStatusError(
            "Client error '422 Unprocessable Entity'", request=request, response=response
        )

        detail = xiaov2board._exception_message(error)

        self.assertIn("422 Unprocessable Entity", detail)
        self.assertIn("The given data was invalid.", detail)
        self.assertIn("network_settings.mode: 不支持该传输模式", detail)

    def test_non_status_error_message_is_unchanged(self):
        error = ValueError("invalid json")
        self.assertEqual(xiaov2board._exception_message(error), "invalid json")

    @patch("app.services.xiaov2board.runtime_config")
    def test_agent_install_config_requires_and_returns_server_token(self, runtime_config):
        runtime_config.return_value = xiaov2board.RuntimeConfig(
            True,
            "https://panel.example.com/",
            "admin",
            "a@b.c",
            "pwd",
            True,
            "database",
            "server-token",
        )
        self.assertEqual(
            xiaov2board.agent_install_config(),
            ("https://panel.example.com", "server-token"),
        )

    @patch("app.services.xiaov2board.decrypt_secret", return_value="db-password")
    @patch("app.services.xiaov2board.SessionLocal")
    def test_database_config_has_priority(self, session_local, _decrypt):
        row = SimpleNamespace(
            enabled=True,
            base_url="https://db-panel.example.com/",
            admin_path="db-admin",
            email="db@example.com",
            password_enc="encrypted",
            verify_ssl=False,
        )
        session_local.return_value.query.return_value.filter.return_value.first.return_value = row

        config = xiaov2board.runtime_config()

        self.assertEqual(config.base_url, "https://db-panel.example.com")
        self.assertEqual(config.password, "db-password")
        self.assertFalse(config.verify_ssl)
        self.assertEqual(config.source, "database")
        session_local.return_value.close.assert_called_once()

    @patch("app.services.xiaov2board.get_settings")
    @patch("app.services.xiaov2board._auth", return_value="jwt")
    @patch("app.services.xiaov2board._nodes")
    @patch("app.services.xiaov2board.httpx.Client")
    def test_sync_changes_only_persistent_host_fields(
        self, client_cls, nodes, _auth, settings
    ):
        settings.return_value = SimpleNamespace(
            xiaov2board_url="https://panel.example.com",
            xiaov2board_admin_path="admin-path",
            xiaov2board_email="admin@example.com",
            xiaov2board_password="example",
            xiaov2board_verify_ssl=True,
        )
        nodes.return_value = [
            {
                "id": 7,
                "type": "v2node",
                "name": "HK",
                "host": "198.51.100.1",
                "group_id": [1],
                "port": 443,
                "server_port": 443,
                "online": 9,
                "available_status": 2,
                "install_command": "sensitive-runtime-output",
            }
        ]
        client = MagicMock()
        client_cls.return_value.__enter__.return_value = client
        response = MagicMock()
        response.json.return_value = {"data": True}
        client.post.return_value = response

        result = xiaov2board.sync_node_ip("v2node", 7, "203.0.113.20", 8443)

        payload = client.post.call_args.kwargs["json"]
        self.assertEqual(payload["host"], "203.0.113.20")
        self.assertEqual(payload["id"], 7)
        self.assertEqual(payload["port"], 8443)
        self.assertEqual(payload["server_port"], 443)
        self.assertNotIn("online", payload)
        self.assertNotIn("install_command", payload)
        self.assertEqual(result["old_ip"], "198.51.100.1")
        self.assertEqual(result["old_port"], 443)
        self.assertEqual(result["new_port"], 8443)
        self.assertTrue(
            xiaov2board.get_node_status_from_nodes(
                nodes.return_value, "v2node", 7
            )["online"]
        )

        unchanged = xiaov2board.sync_node_ip("v2node", 7, "203.0.113.21")
        unchanged_payload = client.post.call_args.kwargs["json"]
        self.assertEqual(unchanged_payload["host"], "203.0.113.21")
        self.assertEqual(unchanged_payload["port"], 443)
        self.assertEqual(unchanged_payload["server_port"], 443)
        self.assertEqual(unchanged["new_port"], 443)

    def test_port_value_preserves_real_protocol_field_types(self):
        self.assertEqual(xiaov2board._port_value_like("443", 8443), "8443")
        self.assertEqual(xiaov2board._port_value_like(443, 8443), 8443)
        self.assertEqual(xiaov2board._port_value_like("50000-53000", 8443), "8443")
        self.assertEqual(xiaov2board._port_value_like(8443, "50000-53000"), "50000-53000")
        xiaov2board._validate_port_value("50000-53000")

    def test_server_port_is_never_used_as_the_client_port(self):
        node = {
            "id": 7,
            "type": "v2node",
            "host": "203.0.113.7",
            "port": None,
            "server_port": 2443,
        }

        self.assertIsNone(xiaov2board._public_node(node)["port"])
        self.assertEqual(xiaov2board._editable_payload(node, 7)["server_port"], 2443)

    def test_node_status_can_use_an_existing_snapshot_without_http(self):
        snapshot = [
            {
                "id": 7,
                "type": "v2node",
                "name": "Tokyo",
                "host": "203.0.113.7",
                "port": 443,
                "available_status": 1,
                "upload_bytes": 120,
                "download_bytes": 340,
            }
        ]

        status = xiaov2board.get_node_status_from_nodes(snapshot, "v2node", 7)

        self.assertTrue(status["online"])
        self.assertEqual(status["upload_bytes"], 120)
        self.assertEqual(status["download_bytes"], 340)

    @patch("app.services.xiaov2board.runtime_config")
    @patch("app.services.xiaov2board._auth", return_value="jwt")
    @patch("app.services.xiaov2board.httpx.Client")
    def test_create_v2node_uses_unified_save_and_omits_generated_keys(
        self, client_cls, _auth, runtime_config
    ):
        runtime_config.return_value = xiaov2board.RuntimeConfig(
            True, "https://panel.example.com", "admin", "a@b.c", "pwd", True, "database"
        )
        client = MagicMock()
        client_cls.return_value.__enter__.return_value = client
        client.post.return_value.json.return_value = {"data": True}

        result = xiaov2board.create_node(
            group_id=[1, 2],
            name="Tokyo Reality",
            host="203.0.113.10",
            port=443,
            server_port=2443,
            protocol="vless",
            tls=2,
            network="tcp",
            disable_sni=0,
            zero_rtt_handshake=0,
            rate=1,
            tls_settings={
                "dest": "example.com:443",
                "private_key": "must-not-leave-panel",
                "publicKey": "must-not-leave-panel",
            },
            encryption="mlkem768x25519plus",
            encryption_settings={
                "public_key": "must-not-leave-panel",
                "padding": "enabled",
            },
        )

        url = client.post.call_args.args[0]
        payload = client.post.call_args.kwargs["json"]
        self.assertTrue(url.endswith("/server/v2node/save"))
        self.assertNotIn("id", payload)
        self.assertEqual(payload["server_port"], 2443)
        self.assertEqual(payload["tls_settings"], {"dest": "example.com:443"})
        self.assertEqual(payload["encryption_settings"], {"padding": "enabled"})
        self.assertTrue(result["created"])

    @patch("app.services.xiaov2board.runtime_config")
    @patch("app.services.xiaov2board._auth", return_value="jwt")
    @patch("app.services.xiaov2board.httpx.Client")
    def test_update_v2node_sends_only_requested_fields(
        self, client_cls, _auth, runtime_config
    ):
        runtime_config.return_value = xiaov2board.RuntimeConfig(
            True, "https://panel.example.com", "admin", "a@b.c", "pwd", True, "database"
        )
        client = MagicMock()
        client_cls.return_value.__enter__.return_value = client
        client.post.return_value.json.return_value = {"data": True}

        result = xiaov2board.update_node(17, name="新名称", show=0)

        self.assertEqual(
            client.post.call_args.kwargs["json"],
            {"id": 17, "name": "新名称", "show": 0},
        )
        self.assertTrue(result["updated"])

    @patch("app.services.xiaov2board.runtime_config")
    @patch("app.services.xiaov2board._auth", return_value="jwt")
    @patch("app.services.xiaov2board._nodes")
    @patch("app.services.xiaov2board.httpx.Client")
    def test_create_from_template_uses_full_fields_and_discovers_new_id(
        self, client_cls, nodes, _auth, runtime_config
    ):
        runtime_config.return_value = xiaov2board.RuntimeConfig(
            True, "https://panel.example.com", "admin", "a@b.c", "pwd", True, "database"
        )
        template = {
            "id": 31,
            "type": "v2node",
            "group_id": [1],
            "name": "VLESS XHTTP REALITY template",
            "host": "template.invalid",
            "port": 443,
            "server_port": 2443,
            "protocol": "vless",
            "tls": 2,
            "network": "xhttp",
            "disable_sni": 0,
            "zero_rtt_handshake": 0,
            "rate": 1,
            "listen_ip": "0.0.0.0",
            "tls_settings": {
                "dest": "example.com:443",
                "serverNames": ["example.com"],
                "private_key": "panel-owned",
            },
            "network_settings": {"mode": "auto"},
            "tags": ["template", "reality"],
            "show": 0,
        }
        created_node = {
            **template,
            "id": 44,
            "name": "new-instance",
            "host": "203.0.113.44",
            "tags": ["reality"],
        }
        nodes.side_effect = [[template], [template, created_node]]
        client = MagicMock()
        client_cls.return_value.__enter__.return_value = client
        client.post.return_value.json.return_value = {"data": True}

        result = xiaov2board.create_node_from_template(
            31, name="new-instance", host="203.0.113.44"
        )

        payload = client.post.call_args.kwargs["json"]
        self.assertEqual(result["id"], 44)
        self.assertEqual(payload["name"], "new-instance")
        self.assertEqual(payload["host"], "203.0.113.44")
        self.assertEqual(payload["port"], 443)
        self.assertEqual(payload["server_port"], 2443)
        self.assertEqual(payload["tags"], ["reality"])
        self.assertEqual(payload["show"], 0)
        self.assertNotIn("id", payload)
        self.assertNotIn("private_key", payload["tls_settings"])

    def test_reality_direct_auto_deploy_validation_accepts_three_profiles(self):
        base = {
            "type": "v2node",
            "protocol": "vless",
            "tls": 2,
            "listen_ip": "0.0.0.0",
            "port": 443,
            "server_port": 443,
        }
        profiles = [
            ({**base, "network": "xhttp", "flow": "", "network_settings": {"mode": "auto"}}, "xhttp-auto"),
            ({**base, "network": "xhttp", "flow": None, "network_settings": {"mode": "packet-up"}}, "xhttp-packet-up"),
            (
                {
                    **base,
                    "network": "tcp",
                    "flow": "xtls-rprx-vision",
                    "network_settings": {"header": {"type": "none"}},
                },
                "tcp-vision",
            ),
        ]

        for node, expected in profiles:
            with self.subTest(expected=expected):
                self.assertEqual(
                    xiaov2board.validate_reality_direct_auto_deploy_template(node),
                    expected,
                )

    def test_reality_direct_auto_deploy_validation_rejects_bad_flow_and_nginx(self):
        base = {
            "type": "v2node",
            "protocol": "vless",
            "tls": 2,
            "listen_ip": "0.0.0.0",
            "port": 443,
            "server_port": 443,
        }
        invalid = [
            ({**base, "network": "xhttp", "flow": "xtls-rprx-vision", "network_settings": {"mode": "auto"}}, "不能设置 flow"),
            ({**base, "network": "tcp", "flow": "", "network_settings": {"header": {"type": "none"}}}, "必须设置 flow=xtls-rprx-vision"),
            ({**base, "network": "tcp", "flow": "xtls-rprx-vision", "network_settings": {}}, "header.type=none"),
            ({**base, "listen_ip": "127.0.0.1", "network": "xhttp", "network_settings": {"mode": "packet-up"}}, "需要机器上有 Nginx 反代，尚未支持自动部署"),
        ]

        for node, message in invalid:
            with self.subTest(message=message):
                with self.assertRaisesRegex(xiaov2board.Xiaov2boardError, message):
                    xiaov2board.validate_reality_direct_auto_deploy_template(node)

    def test_nginx_cover_auto_deploy_validation_returns_script_metadata(self):
        result = xiaov2board.validate_nginx_cover_auto_deploy_template(
            {
                "protocol": "vless",
                "tls": 1,
                "listen_ip": "127.0.0.1",
                "port": 443,
                "server_port": 443,
                "network": "xhttp",
                "network_settings": {
                    "mode": "packet-up",
                    "path": "/edge/stream",
                    "trusted_x_forwarded_for": ["X-V2Node-Proxy"],
                },
                "tls_settings": {
                    "cert_mode": "http",
                    "cert_file": "/etc/v2node/{domain}.cer",
                    "key_file": "/etc/v2node/{domain}.key",
                },
            }
        )

        self.assertEqual(result["profile"], "nginx-cover")
        self.assertEqual(result["cert_mode"], "http")
        self.assertEqual(result["xhttp_path"], "/edge/stream")
        self.assertEqual(result["cert_file"], "/etc/v2node/{domain}.cer")

    def test_nginx_cover_validation_reports_specific_bad_rule(self):
        node = {
            "protocol": "vless",
            "tls": 1,
            "listen_ip": "127.0.0.1",
            "port": 443,
            "server_port": 443,
            "network": "xhttp",
            "network_settings": {
                "mode": "packet-up",
                "path": "/",
                "trusted_x_forwarded_for": ["X-V2Node-Proxy"],
            },
            "tls_settings": {"cert_mode": "dns"},
        }
        with self.assertRaisesRegex(xiaov2board.Xiaov2boardError, "非根、安全路径"):
            xiaov2board.validate_nginx_cover_auto_deploy_template(node)

    @patch("app.services.xiaov2board.runtime_config")
    @patch("app.services.xiaov2board._auth", return_value="jwt")
    @patch("app.services.xiaov2board._nodes")
    @patch("app.services.xiaov2board.httpx.Client")
    def test_nginx_template_is_accepted_for_auto_deploy(
        self, client_cls, nodes, _auth, runtime_config
    ):
        runtime_config.return_value = xiaov2board.RuntimeConfig(
            True, "https://panel.example.com", "admin", "a@b.c", "pwd", True, "database"
        )
        template = {
            "id": 31,
            "type": "v2node",
            "tags": ["template"],
            "show": 0,
            "group_id": [1],
            "name": "nginx-template",
            "host": "template.invalid",
            "protocol": "vless",
            "tls": 1,
            "listen_ip": "127.0.0.1",
            "port": 443,
            "server_port": 443,
            "network": "xhttp",
            "disable_sni": 0,
            "zero_rtt_handshake": 0,
            "rate": 1,
            "network_settings": {
                "mode": "packet-up",
                "path": "/edge",
                "trusted_x_forwarded_for": ["X-V2Node-Proxy"],
            },
            "tls_settings": {"cert_mode": "dns"},
        }
        created = {
            **template,
            "id": 32,
            "name": "new-instance",
            "host": "edge.example.com",
            "tags": [],
        }
        nodes.side_effect = [[template], [template, created]]
        client = MagicMock()
        client_cls.return_value.__enter__.return_value = client
        client.post.return_value.json.return_value = {"data": True}

        result = xiaov2board.create_node_from_template(
            31,
            name="new-instance",
            host="edge.example.com",
            require_auto_deployable=True,
        )

        self.assertEqual(result["id"], 32)
        self.assertEqual(result["deployment"]["profile"], "nginx-cover")
        self.assertEqual(result["deployment"]["cert_mode"], "dns")

    @patch("app.services.xiaov2board.runtime_config")
    @patch("app.services.xiaov2board._auth", return_value="jwt")
    @patch("app.services.xiaov2board.httpx.Client")
    def test_copy_v2node_uses_copy_endpoint(self, client_cls, _auth, runtime_config):
        runtime_config.return_value = xiaov2board.RuntimeConfig(
            True, "https://panel.example.com", "admin", "a@b.c", "pwd", True, "database"
        )
        client = MagicMock()
        client_cls.return_value.__enter__.return_value = client
        client.post.return_value.json.return_value = {"data": True}

        result = xiaov2board.copy_node(21)

        self.assertTrue(client.post.call_args.args[0].endswith("/server/v2node/copy"))
        self.assertEqual(client.post.call_args.kwargs["json"], {"id": 21})
        self.assertTrue(result["copied"])

    def test_v2node_list_exposes_editable_fields_without_generated_keys(self):
        node = xiaov2board._public_node(
            {
                "id": 8,
                "type": "v2node",
                "name": "HK",
                "host": "203.0.113.8",
                "port": 443,
                "server_port": 2443,
                "protocol": "vless",
                "tls": 2,
                "tls_settings": {"dest": "example.com:443", "private_key": "secret"},
            }
        )

        self.assertEqual(node["server_port"], 2443)
        self.assertEqual(node["protocol"], "vless")
        self.assertEqual(node["tls_settings"], {"dest": "example.com:443"})

    @patch("app.services.xiaov2board.runtime_config")
    @patch("app.services.xiaov2board._auth", return_value="jwt")
    @patch("app.services.xiaov2board._nodes")
    @patch("app.services.xiaov2board.httpx.Client")
    def test_disable_node_preserves_configuration(
        self, client_cls, nodes, _auth, runtime_config
    ):
        runtime_config.return_value = xiaov2board.RuntimeConfig(
            True, "https://panel.example.com", "admin", "a@b.c", "pwd", True, "database"
        )
        nodes.return_value = [
            {
                "id": 9,
                "type": "v2node",
                "name": "Tokyo",
                "host": "203.0.113.9",
                "port": 443,
                "server_port": 2443,
                "show": True,
                "group_ids": [1],
                "online": 2,
                "u": 100,
                "d": 200,
            }
        ]
        client = MagicMock()
        client_cls.return_value.__enter__.return_value = client
        client.post.return_value.json.return_value = {"data": True}

        result = xiaov2board.set_node_enabled("v2node", 9, False)

        payload = client.post.call_args.kwargs["json"]
        self.assertEqual(payload["show"], 0)
        self.assertIs(type(payload["show"]), int)
        self.assertEqual(payload["server_port"], 2443)
        self.assertEqual(payload["group_ids"], [1])
        self.assertNotIn("online", payload)
        self.assertNotIn("u", payload)
        self.assertFalse(result["enabled"])

    @patch("app.services.xiaov2board.runtime_config")
    @patch("app.services.xiaov2board._auth", return_value="jwt")
    @patch("app.services.xiaov2board.httpx.Client")
    def test_delete_node_uses_drop_endpoint(self, client_cls, _auth, runtime_config):
        runtime_config.return_value = xiaov2board.RuntimeConfig(
            True, "https://panel.example.com", "admin", "a@b.c", "pwd", True, "database"
        )
        client = MagicMock()
        client_cls.return_value.__enter__.return_value = client
        client.post.return_value.json.return_value = {"data": True}

        result = xiaov2board.delete_node("v2node", 11)

        self.assertTrue(client.post.call_args.args[0].endswith("/server/v2node/drop"))
        self.assertEqual(client.post.call_args.kwargs["json"], {"id": 11})
        self.assertTrue(result["deleted"])


if __name__ == "__main__":
    unittest.main()
