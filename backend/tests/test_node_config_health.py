import copy
import unittest

from app.services import xiaov2board


def _node(protocol: str, **overrides):
    tls = 1 if protocol in {"trojan", "tuic", "hysteria2", "anytls"} else 0
    node = {
        "id": 1,
        "type": "v2node",
        "group_id": [1],
        "name": f"valid-{protocol}",
        "host": "node.example.com",
        "port": 443,
        "server_port": 443,
        "protocol": protocol,
        "tls": tls,
        "listen_ip": "0.0.0.0",
        "disable_sni": 0,
        "zero_rtt_handshake": 0,
        "rate": 1,
    }
    if protocol == "shadowsocks":
        node.update(network="tcp", cipher="2022-blake3-aes-128-gcm")
    elif protocol in {"vmess", "vless"}:
        node["network"] = "tcp"
    elif protocol == "trojan":
        node.update(
            network="tcp",
            tls_settings={"cert_mode": "self", "allow_insecure": "1"},
        )
    elif protocol == "tuic":
        node.update(
            congestion_control="bbr",
            udp_relay_mode="native",
            tls_settings={"cert_mode": "self", "allow_insecure": "1"},
        )
    elif protocol == "hysteria2":
        node.update(
            up_mbps=0,
            down_mbps=0,
            tls_settings={"cert_mode": "self", "allow_insecure": "1"},
        )
    elif protocol == "anytls":
        node.update(
            network="tcp",
            tls_settings={"cert_mode": "self", "allow_insecure": "1"},
        )
    node.update(overrides)
    return node


def _codes(node):
    return [issue["code"] for issue in xiaov2board.inspect_v2node_config(node)["issues"]]


class NodeProtocolMatrixTest(unittest.TestCase):
    def test_each_supported_protocol_has_a_valid_configuration(self):
        for protocol in (
            "shadowsocks",
            "vmess",
            "vless",
            "trojan",
            "tuic",
            "hysteria2",
            "anytls",
        ):
            with self.subTest(protocol=protocol):
                report = xiaov2board.inspect_v2node_config(_node(protocol))
                self.assertTrue(report["ok"], report["issues"])

    def test_matrix_matches_seven_v2node_protocols(self):
        self.assertEqual(
            set(xiaov2board.PROTOCOL_FIELD_MATRIX),
            {
                "shadowsocks",
                "vmess",
                "vless",
                "trojan",
                "tuic",
                "hysteria2",
                "anytls",
            },
        )

    def test_generic_auto_deploy_validates_each_protocol_from_matrix(self):
        for protocol in (
            "shadowsocks",
            "vmess",
            "vless",
            "trojan",
            "tuic",
            "hysteria2",
            "anytls",
        ):
            with self.subTest(protocol=protocol):
                profile = xiaov2board.validate_auto_deploy_template(_node(protocol))
                self.assertEqual(profile["profile"], "direct-generic")
                self.assertEqual(
                    profile["transport"],
                    "udp" if protocol in {"tuic", "hysteria2"} else "tcp",
                )

    def test_hysteria2_rejects_inapplicable_network_fields(self):
        # network="tcp" is the value the panel's /save forces onto every QUIC row,
        # so it is no longer reported; a transport copied from another protocol is.
        node = _node(
            "hysteria2",
            network="ws",
            network_settings={"path": "/copied-from-vless"},
        )
        issues = xiaov2board.inspect_v2node_config(node)["issues"]
        self.assertIn(
            ("field_not_applicable", "network"),
            [(issue["code"], issue["field"]) for issue in issues],
        )
        self.assertIn(
            ("field_not_applicable", "network_settings"),
            [(issue["code"], issue["field"]) for issue in issues],
        )

    def test_hysteria2_requires_explicit_bandwidth_fields(self):
        node = _node("hysteria2")
        del node["up_mbps"]
        del node["down_mbps"]
        missing = {
            issue["field"]
            for issue in xiaov2board.inspect_v2node_config(node)["issues"]
            if issue["code"] == "missing_required_field"
        }
        self.assertEqual(missing, {"up_mbps", "down_mbps"})

    def test_self_certificate_requires_allow_insecure(self):
        node = _node("hysteria2", tls_settings={"cert_mode": "self"})
        self.assertIn("self_cert_requires_allow_insecure", _codes(node))

    def test_acme_certificate_rejects_ip_host(self):
        for cert_mode in ("http", "dns"):
            tls_settings = {
                "cert_mode": cert_mode,
                "server_name": "node.example.com",
                "provider": "cloudflare",
                "dns_env": {"CF_DNS_API_TOKEN": "masked"},
            }
            with self.subTest(cert_mode=cert_mode):
                self.assertIn(
                    "acme_requires_domain_host",
                    _codes(
                        _node(
                            "anytls",
                            host="203.0.113.8",
                            tls_settings=tls_settings,
                        )
                    ),
                )

    def test_direct_node_must_not_trust_forwarded_for(self):
        self.assertIn(
            "direct_node_trusts_forwarded_for",
            _codes(_node("vless", trusted_x_forwarded_for=["X-V2Node-Proxy"])),
        )

    def test_quic_loopback_listener_is_error_even_with_proxy_marker(self):
        for protocol in ("hysteria2", "tuic"):
            for trusted in (None, ["X-V2Node-Proxy"]):
                with self.subTest(protocol=protocol, trusted=trusted):
                    node = _node(protocol, listen_ip="127.0.0.1",
                                 network_settings={"trusted_x_forwarded_for": trusted})
                    before = copy.deepcopy(node)
                    issues = xiaov2board.inspect_v2node_config(node)["issues"]
                    errors = [issue for issue in issues if issue["field"] == "listen_ip"]
                    self.assertEqual(len(errors), 1)
                    self.assertEqual(errors[0]["severity"], "error")
                    self.assertIn("0.0.0.0", errors[0]["fix"])
                    self.assertEqual(node, before)

    def test_tcp_loopback_listener_keeps_cover_profile_without_false_alarm(self):
        for protocol in ("vless", "anytls"):
            with self.subTest(protocol=protocol):
                issues = xiaov2board.inspect_v2node_config(
                    _node(protocol, listen_ip="127.0.0.1")
                )["issues"]
                self.assertFalse(any(issue["field"] == "listen_ip" for issue in issues))

        nginx_node = _node(
            "vless",
            listen_ip="127.0.0.1",
            network="xhttp",
            network_settings={
                "mode": "packet-up",
                "path": "/xhttp",
                "trusted_x_forwarded_for": ["X-V2Node-Proxy"],
            },
        )
        self.assertNotIn("loopback_without_reverse_proxy", _codes(nginx_node))

    def test_port_hopping_range_need_not_include_server_port(self):
        node = _node("hysteria2", port="50000-53000", server_port=443)
        report = xiaov2board.inspect_v2node_config(node)
        codes = [issue["code"] for issue in report["issues"]]
        self.assertNotIn("port_range_does_not_include_server_port", codes)
        issue = next(
            issue for issue in report["issues"] if issue["code"] == "port_hopping_nat_required"
        )
        self.assertEqual(issue["severity"], "warning")
        self.assertIn("范围不需要包含监听端口", issue["message"])
        self.assertIn("否则所有连接都会失败", issue["fix"])
        self.assertFalse(report["has_errors"], report["issues"])

    def test_port_hopping_range_that_includes_listener_still_warns_about_nat(self):
        self.assertIn(
            "port_hopping_nat_required",
            _codes(_node("hysteria2", port="443,50000-53000", server_port=443)),
        )

    def test_real_certificate_rejects_reality_field_leftovers(self):
        node = _node(
            "anytls",
            tls_settings={
                "cert_mode": "self",
                "allow_insecure": "1",
                "dest": "example.org:443",
                "short_id": "deadbeef",
                "xver": 0,
            },
        )
        issue = next(
            issue
            for issue in xiaov2board.inspect_v2node_config(node)["issues"]
            if issue["code"] == "tls_settings_mode_mismatch"
        )
        self.assertIn("dest", issue["message"])
        self.assertIn("short_id", issue["message"])
        self.assertIn("xver", issue["message"])

    def test_inspection_does_not_mutate_node(self):
        node = _node("hysteria2", network="tcp")
        before = copy.deepcopy(node)
        xiaov2board.inspect_v2node_config(node)
        self.assertEqual(node, before)


if __name__ == "__main__":
    unittest.main()


class PanelInjectedFieldsTest(unittest.TestCase):
    """面板给每行补的默认值不是用户填错的配置，不应报成「协议不适用」。

    依据：2026-09-15 实测，创建 anytls 节点 #32 与模板 #35 时都没有提交
    up_mbps/down_mbps，面板读回却是 0；hysteria2 / tuic 的 network 是保存接口
    兼容占位（AGENTS.md 字段矩阵）。
    """

    def _codes(self, node):
        report = xiaov2board.inspect_v2node_config(node)
        return [issue["field"] for issue in report["issues"] if issue["code"] == "field_not_applicable"]

    def test_anytls_panel_default_bandwidth_is_not_reported(self):
        node = _node("anytls", up_mbps=0, down_mbps=0)
        self.assertNotIn("up_mbps", self._codes(node))
        self.assertNotIn("down_mbps", self._codes(node))

    def test_anytls_real_bandwidth_value_is_still_reported(self):
        node = _node("anytls", up_mbps=100, down_mbps=0)
        self.assertIn("up_mbps", self._codes(node))
        self.assertNotIn("down_mbps", self._codes(node))

    def test_quic_protocols_accept_the_panel_network_placeholder(self):
        for protocol in ("hysteria2", "tuic"):
            with self.subTest(protocol=protocol):
                self.assertNotIn("network", self._codes(_node(protocol, network="tcp")))

    def test_quic_protocols_still_report_a_copied_transport(self):
        # ws/xhttp on a QUIC protocol means the row was copied from another node
        # without cleaning up, which is exactly what the check exists to catch.
        for value in ("ws", "xhttp"):
            with self.subTest(network=value):
                self.assertIn("network", self._codes(_node("hysteria2", network=value)))
