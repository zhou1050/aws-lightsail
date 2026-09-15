import unittest
from unittest.mock import MagicMock, patch

from app.services import xiaov2board


def _hy2(**overrides):
    node = {
        "id": 91,
        "type": "v2node",
        "group_id": [1],
        "name": "ignored",
        "host": "ignored.example.com",
        "port": 443,
        "server_port": 443,
        "protocol": "hysteria2",
        "tls": 1,
        "network": "tcp",
        "disable_sni": 0,
        "zero_rtt_handshake": 0,
        "rate": 1,
        "listen_ip": "0.0.0.0",
        "up_mbps": 0,
        "down_mbps": 0,
        "tls_settings": {
            "cert_mode": "self",
            "allow_insecure": "1",
            "server_name": "must-not-be-fixed.example.com",
        },
        "tags": ["fast"],
        "show": 1,
    }
    node.update(overrides)
    return node


class NodeTemplateTest(unittest.TestCase):
    def test_save_as_template_keeps_name_and_forces_hidden_tag_and_host_placeholder(self):
        fields = _hy2()
        fields.pop("id")
        fields.pop("type")
        with patch.object(xiaov2board, "create_node", return_value={"created": True}) as create:
            result = xiaov2board.create_template(**fields)

        payload = create.call_args.kwargs
        self.assertEqual(result, {"created": True})
        self.assertEqual(payload["name"], "ignored")
        self.assertEqual(payload["host"], xiaov2board.TEMPLATE_PLACEHOLDER_HOST)
        self.assertEqual(payload["show"], 0)
        self.assertEqual(payload["tags"], ["fast", "template"])
        self.assertNotIn("server_name", payload["tls_settings"])
        self.assertEqual(payload["tls_settings"]["allow_insecure"], "1")

    def test_template_health_ignores_only_placeholder_host(self):
        template = _hy2(name="HY2 100M", host="0.0.0.0", show=0, tags=["template"])
        report = xiaov2board.inspect_v2node_config(template, template_mode=True)
        error_fields = {
            issue["field"] for issue in report["issues"] if issue["severity"] == "error"
        }
        self.assertNotIn("name", error_fields)
        self.assertNotIn("host", error_fields)
        self.assertNotIn("tls_settings.server_name", error_fields)
        self.assertFalse(report["has_errors"], report["issues"])

        missing_name = xiaov2board.inspect_v2node_config(
            {**template, "name": ""}, template_mode=True
        )
        self.assertIn(
            "name",
            {
                issue["field"]
                for issue in missing_name["issues"]
                if issue["severity"] == "error"
            },
        )

    def test_two_templates_keep_their_distinct_user_supplied_names(self):
        first = _hy2(name="HY2-真实证书-100M")
        second = _hy2(name="HY2-自签-50M")
        for fields in (first, second):
            fields.pop("id")
            fields.pop("type")
        with patch.object(xiaov2board, "create_node", return_value={"created": True}) as create:
            xiaov2board.create_template(**first)
            xiaov2board.create_template(**second)

        self.assertEqual(
            [call.kwargs["name"] for call in create.call_args_list],
            ["HY2-真实证书-100M", "HY2-自签-50M"],
        )

    def test_http_template_placeholder_is_auto_deployable(self):
        template = _hy2(
            name="HY2 HTTP",
            host="0.0.0.0",
            show=0,
            tags=["template"],
            tls_settings={"cert_mode": "http"},
        )
        profile = xiaov2board.validate_auto_deploy_template(template, template_mode=True)
        self.assertEqual(profile["profile"], "direct-generic")
        self.assertEqual(profile["cert_mode"], "http")

    def test_nginx_trusted_proxy_capability_is_conditional_and_required(self):
        capability = xiaov2board.v2node_form_capability_catalog()["protocols"]["vless"]["protocol_fields"]["trusted_x_forwarded_for"]
        self.assertEqual(capability["when"], {"listen_ip": "127.0.0.1"})
        self.assertEqual(capability["state"], "required")
        self.assertEqual(capability["must_include"], "X-V2Node-Proxy")
        self.assertNotIn("json_field", capability)
        for protocol in ("hysteria2", "tuic"):
            self.assertNotIn(
                "trusted_x_forwarded_for",
                xiaov2board.v2node_form_capability_catalog()["protocols"][protocol]["protocol_fields"],
            )


def _reality_template(**overrides):
    template = {
        "id": 31,
        "type": "v2node",
        "group_id": [1],
        "name": "VLESS-REALITY-模板",
        "host": "0.0.0.0",
        "port": 443,
        "server_port": 443,
        "protocol": "vless",
        "tls": 2,
        "network": "tcp",
        "flow": "xtls-rprx-vision",
        "disable_sni": 0,
        "zero_rtt_handshake": 0,
        "rate": 1,
        "listen_ip": "0.0.0.0",
        "tls_settings": {
            "dest": "fixed.example.com",
            "server_name": "fixed.example.com",
            "short_id": "preserved-short-id",
            "xver": 0,
        },
        "tags": ["template"],
        "show": 0,
    }
    template.update(overrides)
    return template


class RealityTemplateSniTest(unittest.TestCase):
    def test_fixed_sni_template_still_requires_selection(self):
        requirements = xiaov2board.template_requirements(_reality_template())
        self.assertTrue(requirements["needs_reality_sni"])
        self.assertTrue(requirements["has_fixed_reality_sni"])
        self.assertFalse(requirements["needs_domain"])

        clean = xiaov2board.template_requirements(_reality_template(tls_settings={"short_id": "x"}))
        self.assertTrue(clean["needs_reality_sni"])
        self.assertFalse(clean["has_fixed_reality_sni"])

    def test_only_one_of_dest_or_server_name_counts_as_fixed(self):
        for tls_settings in ({"dest": "fixed.example.com"}, {"server_name": "fixed.example.com"}):
            requirements = xiaov2board.template_requirements(_reality_template(tls_settings=tls_settings))
            self.assertTrue(requirements["has_fixed_reality_sni"])

    def test_fixed_sni_template_health_is_warning_not_error(self):
        report = xiaov2board.inspect_v2node_config(_reality_template(), template_mode=True)
        fixed = [issue for issue in report["issues"] if issue["code"] == "template_fixed_reality_sni"]
        self.assertEqual(len(fixed), 1)
        self.assertEqual(fixed[0]["severity"], "warning")
        self.assertFalse(report["has_errors"], report["issues"])

        clean = xiaov2board.inspect_v2node_config(
            _reality_template(tls_settings={"short_id": "x"}), template_mode=True
        )
        self.assertNotIn("template_fixed_reality_sni", [issue["code"] for issue in clean["issues"]])

    def test_regular_reality_node_is_not_flagged_as_fixed_template(self):
        node = _reality_template(host="203.0.113.8", tags=[], show=1)
        codes = [issue["code"] for issue in xiaov2board.inspect_v2node_config(node)["issues"]]
        self.assertNotIn("template_fixed_reality_sni", codes)

    def test_hy2_and_anytls_requirements_are_unchanged(self):
        cases = [
            (_hy2(tls_settings={"cert_mode": "http"}), {"cert_mode": "http", "needs_domain": True}),
            (_hy2(tls_settings={"cert_mode": "dns"}), {"cert_mode": "dns", "needs_domain": True}),
            (_hy2(tls_settings={"cert_mode": "self", "allow_insecure": "1", "server_name": "x.example.com"}),
             {"cert_mode": "self", "needs_domain": False}),
            (_hy2(protocol="anytls", tls_settings={"cert_mode": "self", "allow_insecure": "1"}),
             {"cert_mode": "self", "needs_domain": False}),
            (_hy2(protocol="anytls", tls=2, tls_settings={"dest": "fixed.example.com", "server_name": "fixed.example.com"}),
             {"cert_mode": None, "needs_domain": False}),
        ]
        for node, expected in cases:
            requirements = xiaov2board.template_requirements(node)
            self.assertEqual(requirements["cert_mode"], expected["cert_mode"])
            self.assertEqual(requirements["needs_domain"], expected["needs_domain"])
            self.assertFalse(requirements["needs_reality_sni"])
            self.assertFalse(requirements["has_fixed_reality_sni"])

    @patch("app.services.xiaov2board.runtime_config")
    @patch("app.services.xiaov2board._auth", return_value="jwt")
    @patch("app.services.xiaov2board._nodes")
    @patch("app.services.xiaov2board.httpx.Client")
    def test_selected_sni_overrides_fixed_template_sni_and_keeps_other_tls_fields(
        self, client_cls, nodes, _auth, runtime_config
    ):
        runtime_config.return_value = xiaov2board.RuntimeConfig(
            True, "https://panel.example.com", "admin", "a@b.c", "pwd", True, "database"
        )
        template = _reality_template()
        created = {**template, "id": 32, "name": "new-instance", "host": "203.0.113.9", "tags": [], "show": 1}
        nodes.side_effect = [[template], [template, created]]
        client_cls.return_value.__enter__.return_value = MagicMock()

        with patch.object(xiaov2board, "create_node", return_value={"created": True}) as create:
            xiaov2board.create_node_from_template(
                31,
                name="new-instance",
                host="203.0.113.9",
                tls_settings_overrides={"dest": "chosen.example.com", "server_name": "chosen.example.com"},
            )

        tls_settings = create.call_args.kwargs["tls_settings"]
        self.assertEqual(tls_settings["dest"], "chosen.example.com")
        self.assertEqual(tls_settings["server_name"], "chosen.example.com")
        self.assertNotIn("server_names", tls_settings)
        self.assertEqual(tls_settings["short_id"], "preserved-short-id")


if __name__ == "__main__":
    unittest.main()
