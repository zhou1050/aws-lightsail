import unittest
from unittest.mock import patch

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


if __name__ == "__main__":
    unittest.main()
