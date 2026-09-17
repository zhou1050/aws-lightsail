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

    @patch("app.services.xiaov2board.runtime_config")
    @patch("app.services.xiaov2board._auth", return_value="jwt")
    @patch("app.services.xiaov2board._nodes")
    @patch("app.services.xiaov2board.httpx.Client")
    def test_edit_existing_hysteria_range_preserves_port_verbatim(
        self, client_cls, nodes, _auth, runtime_config
    ):
        runtime_config.return_value = xiaov2board.RuntimeConfig(
            True, "https://panel.example.com", "admin", "a@b.c", "pwd", True, "database"
        )
        nodes.return_value = [_raw_reality_node(
            protocol="hysteria2",
            tls=1,
            port="50000-53000",
            server_port=52000,
            tls_settings={"cert_mode": "self", "allow_insecure": "1"},
        )]
        client = MagicMock()
        client_cls.return_value.__enter__.return_value = client
        client.post.return_value.json.return_value = {"data": True}

        xiaov2board.update_node(17, name="HY2 renamed")

        self.assertEqual(client.post.call_args.kwargs["json"]["port"], "50000-53000")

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
                "short_id": "11223344",
                "fingerprint": "chrome",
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
        # short_id/fingerprint are not secrets the panel owns, unlike the key pair above.
        self.assertEqual(
            payload["tls_settings"],
            {"dest": "example.com:443", "short_id": "11223344", "fingerprint": "chrome"},
        )
        self.assertEqual(payload["encryption_settings"], {"padding": "enabled"})
        self.assertTrue(result["created"])

    @patch("app.services.xiaov2board.runtime_config")
    @patch("app.services.xiaov2board._auth", return_value="jwt")
    @patch("app.services.xiaov2board._nodes")
    @patch("app.services.xiaov2board.httpx.Client")
    def test_update_v2node_sends_full_panel_payload_and_preserves_original_fields(
        self, client_cls, nodes, _auth, runtime_config
    ):
        runtime_config.return_value = xiaov2board.RuntimeConfig(
            True, "https://panel.example.com", "admin", "a@b.c", "pwd", True, "database"
        )
        nodes.return_value = [{**_raw_reality_node(name="旧名称"), "online": 3, "available_status": 1}]
        client = MagicMock()
        client_cls.return_value.__enter__.return_value = client
        client.post.return_value.json.return_value = {"data": True}

        result = xiaov2board.update_node(17, name="新名称", rate=1.5, show=0)

        payload = client.post.call_args.kwargs["json"]
        self.assertTrue(xiaov2board.V2NODE_REQUIRED_FIELDS.issubset(payload))
        self.assertEqual(payload["id"], 17)
        self.assertEqual(payload["name"], "新名称")
        self.assertEqual(payload["rate"], 1.5)
        self.assertEqual(payload["show"], 0)
        self.assertEqual(payload["host"], "203.0.113.17")
        self.assertEqual(payload["port"], 443)
        self.assertEqual(payload["server_port"], 2443)
        self.assertEqual(payload["protocol"], "vless")
        self.assertEqual(payload["tls_settings"]["private_key"], "panel-private-key")
        self.assertEqual(payload["tls_settings"]["public_key"], "panel-public-key")
        self.assertEqual(payload["tls_settings"]["short_id"], "11223344")
        self.assertEqual(payload["tls_settings"]["fingerprint"], "chrome")
        self.assertEqual(payload["encryption_settings"]["ech_key"], "panel-ech-key")
        self.assertNotIn("online", payload)
        self.assertNotIn("available_status", payload)
        self.assertTrue(result["updated"])

    @patch("app.services.xiaov2board.runtime_config")
    @patch("app.services.xiaov2board._auth", return_value="jwt")
    @patch("app.services.xiaov2board._nodes")
    @patch("app.services.xiaov2board.httpx.Client")
    def test_reality_sni_update_preserves_panel_keys_and_unrelated_fields(
        self, client_cls, nodes, _auth, runtime_config
    ):
        # Panel source: V2nodeController.php save() generates a new keypair when
        # tls=2 and private_key is absent, so an update must echo raw panel keys.
        runtime_config.return_value = xiaov2board.RuntimeConfig(
            True, "https://panel.example.com", "admin", "a@b.c", "pwd", True, "database"
        )
        nodes.return_value = [_raw_reality_node()]
        client = MagicMock()
        client_cls.return_value.__enter__.return_value = client
        client.post.return_value.json.return_value = {"data": True}

        xiaov2board.update_node(
            17,
            tls_settings={
                "dest": "new.example.com:443",
                "server_name": "new.example.com",
                "short_id": "11223344",
                "fingerprint": "chrome",
                "xver": 0,
            },
            encryption_settings={"padding": "new"},
        )

        tls = client.post.call_args.kwargs["json"]["tls_settings"]
        self.assertEqual(tls["dest"], "new.example.com:443")
        self.assertEqual(tls["server_name"], "new.example.com")
        self.assertEqual(tls["private_key"], "panel-private-key")
        self.assertEqual(tls["public_key"], "panel-public-key")
        self.assertEqual(tls["short_id"], "11223344")
        self.assertEqual(tls["fingerprint"], "chrome")
        self.assertEqual(tls["xver"], 0)
        encryption = client.post.call_args.kwargs["json"]["encryption_settings"]
        self.assertEqual(encryption["padding"], "new")
        self.assertEqual(encryption["ech_key"], "panel-ech-key")
        self.assertEqual(encryption["ech_config"], "panel-ech-config")

    @patch("app.services.xiaov2board.runtime_config")
    @patch("app.services.xiaov2board._auth", return_value="jwt")
    @patch("app.services.xiaov2board._nodes")
    @patch("app.services.xiaov2board.httpx.Client")
    def test_reality_update_removes_omitted_ech_server_name_but_keeps_keys(
        self, client_cls, nodes, _auth, runtime_config
    ):
        runtime_config.return_value = xiaov2board.RuntimeConfig(
            True, "https://panel.example.com", "admin", "a@b.c", "pwd", True, "database"
        )
        raw = _raw_reality_node()
        raw["tls_settings"]["ech_server_name"] = "old-ech.example.com"
        nodes.return_value = [raw]
        client = MagicMock()
        client_cls.return_value.__enter__.return_value = client
        client.post.return_value.json.return_value = {"data": True}

        xiaov2board.update_node(
            17,
            tls_settings={
                "dest": "old.example.com:443",
                "server_name": "old.example.com",
                "short_id": "11223344",
                "fingerprint": "chrome",
                "xver": 0,
            },
        )

        tls = client.post.call_args.kwargs["json"]["tls_settings"]
        self.assertNotIn("ech_server_name", tls)
        self.assertEqual(tls["private_key"], "panel-private-key")
        self.assertEqual(tls["public_key"], "panel-public-key")

    @patch("app.services.xiaov2board.runtime_config")
    @patch("app.services.xiaov2board._auth", return_value="jwt")
    @patch("app.services.xiaov2board._nodes")
    @patch("app.services.xiaov2board.httpx.Client")
    def test_reality_update_removes_omitted_ordinary_field(
        self, client_cls, nodes, _auth, runtime_config
    ):
        runtime_config.return_value = xiaov2board.RuntimeConfig(
            True, "https://panel.example.com", "admin", "a@b.c", "pwd", True, "database"
        )
        raw = _raw_reality_node()
        raw["tls_settings"]["reject_unknown_sni"] = 1
        nodes.return_value = [raw]
        client = MagicMock()
        client_cls.return_value.__enter__.return_value = client
        client.post.return_value.json.return_value = {"data": True}

        xiaov2board.update_node(
            17,
            tls_settings={
                "dest": "old.example.com:443",
                "server_name": "old.example.com",
                "short_id": "11223344",
                "fingerprint": "chrome",
                "xver": 0,
            },
        )

        tls = client.post.call_args.kwargs["json"]["tls_settings"]
        self.assertNotIn("reject_unknown_sni", tls)
        self.assertEqual(tls["private_key"], "panel-private-key")
        self.assertEqual(tls["public_key"], "panel-public-key")

    @patch("app.services.xiaov2board.runtime_config")
    @patch("app.services.xiaov2board._auth", return_value="jwt")
    @patch("app.services.xiaov2board._nodes")
    @patch("app.services.xiaov2board.httpx.Client")
    def test_switch_from_tls1_to_reality_submits_no_keys(
        self, client_cls, nodes, _auth, runtime_config
    ):
        runtime_config.return_value = xiaov2board.RuntimeConfig(
            True, "https://panel.example.com", "admin", "a@b.c", "pwd", True, "database"
        )
        nodes.return_value = [_raw_reality_node(
            protocol="hysteria2", tls=1,
            tls_settings={"cert_mode": "self", "allow_insecure": "1"},
        )]
        client = MagicMock()
        client_cls.return_value.__enter__.return_value = client
        client.post.return_value.json.return_value = {"data": True}

        xiaov2board.update_node(
            17, protocol="vless", tls=2,
            tls_settings={
                "dest": "new.example.com:443",
                "server_name": "new.example.com",
                "private_key": "caller-must-not-supply-this",
            },
        )

        tls = client.post.call_args.kwargs["json"]["tls_settings"]
        self.assertEqual(tls, {
            "dest": "new.example.com:443", "server_name": "new.example.com"
        })
        encryption = client.post.call_args.kwargs["json"]["encryption_settings"]
        self.assertNotIn("ech_key", encryption)
        self.assertNotIn("ech_config", encryption)

    @patch("app.services.xiaov2board.runtime_config")
    @patch("app.services.xiaov2board._auth", return_value="jwt")
    @patch("app.services.xiaov2board._nodes")
    @patch("app.services.xiaov2board.httpx.Client")
    def test_switch_from_reality_to_tls1_removes_all_reality_fields(
        self, client_cls, nodes, _auth, runtime_config
    ):
        runtime_config.return_value = xiaov2board.RuntimeConfig(
            True, "https://panel.example.com", "admin", "a@b.c", "pwd", True, "database"
        )
        nodes.return_value = [_raw_reality_node()]
        client = MagicMock()
        client_cls.return_value.__enter__.return_value = client
        client.post.return_value.json.return_value = {"data": True}

        xiaov2board.update_node(
            17, protocol="anytls", tls=1,
            tls_settings={
                "cert_mode": "self", "allow_insecure": "1",
                "server_name": "tls.example.com",
            },
        )

        tls = client.post.call_args.kwargs["json"]["tls_settings"]
        self.assertEqual(tls, {
            "cert_mode": "self", "allow_insecure": "1",
            "server_name": "tls.example.com",
        })
        for field in (
            "dest", "private_key", "public_key", "short_id", "fingerprint", "xver"
        ):
            self.assertNotIn(field, tls)
        encryption = client.post.call_args.kwargs["json"]["encryption_settings"]
        self.assertNotIn("ech_key", encryption)
        self.assertNotIn("ech_config", encryption)

    @patch("app.services.xiaov2board.runtime_config")
    @patch("app.services.xiaov2board._auth", return_value="jwt")
    @patch("app.services.xiaov2board._nodes")
    @patch("app.services.xiaov2board.httpx.Client")
    def test_update_v2node_rejects_server_port_change(
        self, client_cls, nodes, _auth, runtime_config
    ):
        runtime_config.return_value = xiaov2board.RuntimeConfig(
            True, "https://panel.example.com", "admin", "a@b.c", "pwd", True, "database"
        )
        nodes.return_value = [
            {
                "id": 17,
                "type": "v2node",
                "group_id": [1],
                "name": "Tokyo",
                "host": "203.0.113.17",
                "port": 443,
                "server_port": 2443,
                "protocol": "vless",
                "tls": 2,
                "network": "tcp",
                "disable_sni": 0,
                "zero_rtt_handshake": 0,
                "rate": 1,
            }
        ]
        client = MagicMock()
        client_cls.return_value.__enter__.return_value = client

        with self.assertRaisesRegex(
            xiaov2board.Xiaov2boardError, "server_port 必须与面板读回的原值一致"
        ):
            xiaov2board.update_node(17, server_port=443)

        client.post.assert_not_called()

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
                "public_key": "panel-owned-public",
            },
            "network_settings": {"mode": "auto"},
            "encryption_settings": {
                "padding": "enabled",
                "ech_key": "panel-owned-ech",
            },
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
        # New nodes intentionally omit panel-generated keys. Per the panel's
        # V2nodeController.php save(), tls=2 without private_key creates a new pair.
        self.assertNotIn("private_key", payload["tls_settings"])
        self.assertNotIn("public_key", payload["tls_settings"])
        self.assertNotIn("ech_key", payload["encryption_settings"])

    @patch("app.services.xiaov2board.runtime_config")
    @patch("app.services.xiaov2board._auth", return_value="jwt")
    @patch("app.services.xiaov2board._nodes")
    @patch("app.services.xiaov2board.httpx.Client")
    def test_create_from_template_group_id_override_replaces_template_value(
        self, client_cls, nodes, _auth, runtime_config
    ):
        runtime_config.return_value = xiaov2board.RuntimeConfig(
            True, "https://panel.example.com", "admin", "a@b.c", "pwd", True, "database"
        )
        template = {
            "id": 31,
            "type": "v2node",
            "group_id": [1, 6, 5],
            "name": "template",
            "host": "template.invalid",
            "port": 443,
            "server_port": 2443,
            "protocol": "vless",
            "tls": 0,
            "network": "tcp",
            "disable_sni": 0,
            "zero_rtt_handshake": 0,
            "rate": 1,
            "listen_ip": "0.0.0.0",
            "tags": ["template"],
            "show": 0,
        }
        created_node = {**template, "id": 44, "name": "new-instance", "host": "203.0.113.44"}
        nodes.side_effect = [[template], [template, created_node]]
        client = MagicMock()
        client_cls.return_value.__enter__.return_value = client
        client.post.return_value.json.return_value = {"data": True}

        xiaov2board.create_node_from_template(
            31, name="new-instance", host="203.0.113.44", group_id=[1]
        )

        payload = client.post.call_args.kwargs["json"]
        self.assertEqual(payload["group_id"], [1])

    @patch("app.services.xiaov2board.runtime_config")
    @patch("app.services.xiaov2board._auth", return_value="jwt")
    @patch("app.services.xiaov2board._nodes")
    @patch("app.services.xiaov2board.httpx.Client")
    def test_create_from_template_drops_stale_forwarded_for_when_not_local(
        self, client_cls, nodes, _auth, runtime_config
    ):
        runtime_config.return_value = xiaov2board.RuntimeConfig(
            True, "https://panel.example.com", "admin", "a@b.c", "pwd", True, "database"
        )
        template = {
            "id": 31,
            "type": "v2node",
            "group_id": [1],
            "name": "template",
            "host": "template.invalid",
            "port": 443,
            "server_port": 2443,
            "protocol": "vless",
            "tls": 0,
            "network": "tcp",
            "disable_sni": 0,
            "zero_rtt_handshake": 0,
            "rate": 1,
            # Left over from when this template used the Nginx-cover preset.
            "listen_ip": "0.0.0.0",
            "trusted_x_forwarded_for": ["X-V2Node-Proxy"],
            "tags": ["template"],
            "show": 0,
        }
        created_node = {**template, "id": 44, "name": "new-instance", "host": "203.0.113.44"}
        nodes.side_effect = [[template], [template, created_node]]
        client = MagicMock()
        client_cls.return_value.__enter__.return_value = client
        client.post.return_value.json.return_value = {"data": True}

        xiaov2board.create_node_from_template(
            31, name="new-instance", host="203.0.113.44"
        )

        payload = client.post.call_args.kwargs["json"]
        self.assertNotIn("trusted_x_forwarded_for", payload)

    def test_template_fields_strips_short_id_and_stale_forwarded_for(self):
        fields = xiaov2board._template_fields(
            {
                "protocol": "vless",
                "tls": 2,
                "listen_ip": "0.0.0.0",
                "trusted_x_forwarded_for": ["X-V2Node-Proxy"],
                "tls_settings": {
                    "dest": "example.com:443",
                    "server_name": "example.com",
                    "short_id": "11223344",
                    "fingerprint": "chrome",
                },
            }
        )

        self.assertNotIn("trusted_x_forwarded_for", fields)
        self.assertNotIn("dest", fields["tls_settings"])
        self.assertNotIn("server_name", fields["tls_settings"])
        self.assertNotIn("short_id", fields["tls_settings"])
        # Fingerprint is a style preference, not a per-node identifier; templates keep it.
        self.assertEqual(fields["tls_settings"]["fingerprint"], "chrome")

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

    @patch("app.services.xiaov2board.get_settings")
    @patch("app.services.xiaov2board.runtime_config")
    @patch("app.services.xiaov2board._auth", return_value="jwt")
    @patch("app.services.xiaov2board._save_node", return_value=True)
    @patch("app.services.xiaov2board._nodes")
    @patch("app.services.xiaov2board.httpx.Client")
    def test_node_write_invalidates_snapshot_cache(
        self, client_cls, nodes, _save_node, _auth, runtime_config, settings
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

        xiaov2board.list_nodes()
        xiaov2board.list_nodes()
        xiaov2board.create_node(
            group_id=[1],
            name="new-node",
            host="203.0.113.18",
            port=443,
            server_port=443,
            protocol="vless",
            tls=2,
            network="tcp",
            disable_sni=0,
            zero_rtt_handshake=0,
            rate=1,
        )
        xiaov2board.list_nodes()

        self.assertEqual(nodes.call_count, 2)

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
        xiaov2board.update_node(8, name="Tokyo new")
        xiaov2board.create_node(
            group_id=[1],
            name="new-node",
            host="203.0.113.28",
            port=443,
            server_port=443,
            protocol="vless",
            tls=2,
            network="tcp",
            disable_sni=0,
            zero_rtt_handshake=0,
            rate=1,
        )
        xiaov2board.copy_node(8)
        xiaov2board.set_node_enabled("v2node", 8, False)
        xiaov2board.delete_node("v2node", 8)

        self.assertEqual(invalidate_nodes.call_count, 6)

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
