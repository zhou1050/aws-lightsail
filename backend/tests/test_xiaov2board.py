import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx

from app.services import xiaov2board, xiaov2board_cache


def _raw_reality_node(**overrides):
    node = {
        "id": 17,
        "type": "v2node",
        "group_id": [1],
        "name": "Tokyo REALITY",
        "host": "203.0.113.17",
        "port": 443,
        "server_port": 2443,
        "protocol": "vless",
        "tls": 2,
        "network": "tcp",
        "disable_sni": 0,
        "zero_rtt_handshake": 0,
        "rate": 1,
        "show": 1,
        "tls_settings": {
            "dest": "old.example.com:443",
            "server_name": "old.example.com",
            "private_key": "panel-private-key",
            "public_key": "panel-public-key",
            "short_id": "11223344",
            "fingerprint": "chrome",
            "xver": 0,
        },
        "encryption_settings": {
            "padding": "old",
            "ech_key": "panel-ech-key",
            "ech_config": "panel-ech-config",
        },
    }
    node.update(overrides)
    return node


class Xiaov2boardTest(unittest.TestCase):
    def setUp(self):
        xiaov2board_cache.clear()

    def tearDown(self):
        xiaov2board_cache.clear()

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

    @patch("app.services.xiaov2board.get_settings")
    @patch("app.services.xiaov2board.runtime_config")
    @patch("app.services.xiaov2board._auth", return_value="jwt")
    @patch("app.services.xiaov2board._nodes")
    @patch("app.services.xiaov2board.httpx.Client")
    def test_list_nodes_reuses_fresh_panel_snapshot(
        self, client_cls, nodes, _auth, runtime_config, settings
    ):
        settings.return_value = SimpleNamespace(
            xiaov2board_node_cache_ttl_seconds=60
        )
        runtime_config.return_value = xiaov2board.RuntimeConfig(
            True, "https://panel.example.com", "admin", "a@b.c", "pwd", True, "database"
        )
        nodes.return_value = [
            {
                "id": 8,
                "type": "v2node",
                "name": "Tokyo",
                "host": "203.0.113.8",
                "port": 443,
            }
        ]
        client_cls.return_value.__enter__.return_value = MagicMock()

        first = xiaov2board.list_nodes()
        first[0]["name"] = "caller mutation"
        second = xiaov2board.list_nodes()

        self.assertEqual(second[0]["name"], "Tokyo")
        nodes.assert_called_once()

    @patch("app.services.xiaov2board.xiaov2board_cache.invalidate_nodes")
    @patch("app.services.xiaov2board.runtime_config")
    @patch("app.services.xiaov2board._auth", return_value="jwt")
    @patch("app.services.xiaov2board._save_node", return_value=True)
    @patch("app.services.xiaov2board._nodes")
    @patch("app.services.xiaov2board.httpx.Client")
    def test_every_panel_write_invalidates_node_snapshot(
        self,
        client_cls,
        nodes,
        _save_node,
        _auth,
        runtime_config,
        invalidate_nodes,
    ):
        runtime_config.return_value = xiaov2board.RuntimeConfig(
            True, "https://panel.example.com", "admin", "a@b.c", "pwd", True, "database"
        )
        nodes.return_value = [
            {
                "id": 8,
                "type": "v2node",
                "group_id": [1],
                "name": "Tokyo",
                "host": "203.0.113.8",
                "port": 443,
                "server_port": 2443,
                "protocol": "vless",
                "tls": 2,
                "network": "tcp",
                "disable_sni": 0,
                "zero_rtt_handshake": 0,
                "rate": 1,
                "show": 1,
            }
        ]
        client = MagicMock()
        client.post.return_value.json.return_value = {"data": True}
        client_cls.return_value.__enter__.return_value = client

        xiaov2board.sync_node_ip("v2node", 8, "203.0.113.18")
        xiaov2board.set_node_enabled("v2node", 8, False)
        xiaov2board.delete_node("v2node", 8)

        self.assertEqual(invalidate_nodes.call_count, 3)

    @patch("app.services.xiaov2board.get_settings")
    def test_auth_cache_avoids_repeated_panel_login(self, settings):
        settings.return_value = SimpleNamespace(
            xiaov2board_auth_cache_ttl_seconds=600
        )
        config = xiaov2board.RuntimeConfig(
            True, "https://panel.example.com", "admin", "a@b.c", "pwd", True, "database"
        )
        client = MagicMock()
        client.post.return_value.json.return_value = {
            "data": {"auth_data": "cached-jwt"}
        }

        self.assertEqual(xiaov2board._auth(client, config), "cached-jwt")
        self.assertEqual(xiaov2board._auth(client, config), "cached-jwt")

        client.post.assert_called_once()

    @patch("app.services.xiaov2board.get_settings")
    def test_auth_failure_invalidates_session_and_relogs_in(self, settings):
        settings.return_value = SimpleNamespace(
            xiaov2board_auth_cache_ttl_seconds=600
        )
        config = xiaov2board.RuntimeConfig(
            True, "https://panel.example.com", "admin", "a@b.c", "pwd", True, "database"
        )
        cache_key = xiaov2board._cache_key(config)
        xiaov2board_cache.store_auth_snapshot(cache_key, "expired-jwt")
        client = MagicMock()
        client.post.return_value.json.return_value = {
            "data": {"auth_data": "new-jwt"}
        }
        request = httpx.Request("GET", "https://panel.example.com/getNodes")
        response = httpx.Response(401, request=request)
        http_error = httpx.HTTPStatusError(
            "401 Unauthorized", request=request, response=response
        )
        seen: list[str] = []

        def operation(auth_data: str) -> str:
            seen.append(auth_data)
            if auth_data == "expired-jwt":
                try:
                    raise http_error
                except httpx.HTTPStatusError as exc:
                    raise xiaov2board.Xiaov2boardError("鉴权失败") from exc
            return "ok"

        result = xiaov2board._with_auth_retry(client, config, operation)

        self.assertEqual(result, "ok")
        self.assertEqual(seen, ["expired-jwt", "new-jwt"])
        client.post.assert_called_once()


if __name__ == "__main__":
    unittest.main()
