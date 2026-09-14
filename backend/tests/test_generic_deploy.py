import subprocess
import unittest

from app.services import lightsail, xiaov2board


def _build_script(profile: dict) -> str:
    return lightsail.build_instance_user_data(
        None,
        None,
        platform="LINUX_UNIX",
        v2node_deploy=lightsail.V2NodeDeployConfig(
            api_host="https://panel.example.com",
            node_id=88,
            api_key="server-token",
            profile=profile["profile"],
            cert_mode=profile.get("cert_mode"),
            listen_port=profile["listen_port"],
            transport=profile["transport"],
        ),
    )


class GenericAutoDeployTest(unittest.TestCase):
    def test_shadowsocks_uses_non_443_port_and_tcp_health_check(self):
        profile = xiaov2board.validate_auto_deploy_template(
            {
                "protocol": "shadowsocks",
                "tls": 0,
                "listen_ip": "0.0.0.0",
                "port": 8388,
                "server_port": 8388,
                "network": "tcp",
                "cipher": "2022-blake3-aes-128-gcm",
            }
        )

        self.assertEqual(
            profile,
            {
                "profile": "direct-generic",
                "listen_port": 8388,
                "transport": "tcp",
                "cert_mode": None,
            },
        )
        script = _build_script(profile)
        self.assertIn("V2NODE_LISTEN_PORT=8388", script)
        self.assertIn("V2NODE_TRANSPORT=tcp", script)
        self.assertIn("ss -H -ltn", script)
        self.assertNotIn("ss -H -lun", script)
        self.assertIn(
            '"$V2NODE_LISTEN_HOST:$V2NODE_LISTEN_PORT"', script
        )
        subprocess.run(
            ["bash", "-n"], input=script, text=True, capture_output=True, check=True
        )

    def test_hysteria2_uses_udp_health_check(self):
        profile = xiaov2board.validate_auto_deploy_template(
            {
                "protocol": "hysteria2",
                "tls": 1,
                "listen_ip": "0.0.0.0",
                "port": 8443,
                "server_port": 24443,
                "up_mbps": 0,
                "down_mbps": 0,
                "tls_settings": {"cert_mode": "self", "allow_insecure": "1"},
            }
        )

        self.assertEqual(profile["transport"], "udp")
        self.assertEqual(profile["cert_mode"], "self")
        script = _build_script(profile)
        self.assertIn("V2NODE_LISTEN_PORT=24443", script)
        self.assertIn("V2NODE_TRANSPORT=udp", script)
        self.assertIn("ss -H -lun", script)
        self.assertNotIn("ss -H -ltn", script)
        subprocess.run(
            ["bash", "-n"], input=script, text=True, capture_output=True, check=True
        )

    def test_certificate_protocol_requires_cert_mode(self):
        with self.assertRaisesRegex(
            xiaov2board.Xiaov2boardError, "需要 tls_settings.cert_mode"
        ):
            xiaov2board.validate_auto_deploy_template(
                {
                    "protocol": "anytls",
                    "tls": 1,
                    "listen_ip": "0.0.0.0",
                    "port": 443,
                    "server_port": 443,
                    "network": "tcp",
                }
            )

    def test_ssr_is_rejected_explicitly(self):
        with self.assertRaisesRegex(
            xiaov2board.Xiaov2boardError,
            "ssr 不在 v2node 协议表内，不支持自动部署",
        ):
            xiaov2board.validate_auto_deploy_template(
                {
                    "protocol": "ssr",
                    "tls": 0,
                    "listen_ip": "0.0.0.0",
                    "port": 8388,
                    "server_port": 8388,
                }
            )

    def test_generic_http_mode_preflights_port_80(self):
        profile = xiaov2board.validate_auto_deploy_template(
            {
                "protocol": "tuic",
                "tls": 1,
                "listen_ip": "0.0.0.0",
                "port": 443,
                "server_port": 1443,
                "host": "tuic.example.com",
                "tls_settings": {
                    "cert_mode": "http",
                    "server_name": "tuic.example.com",
                },
            }
        )

        script = _build_script(profile)
        self.assertIn(
            "HTTP-01 requires free port 80 before v2node installation", script
        )
        self.assertNotIn(
            '[ "$V2NODE_DEPLOY_PROFILE" = nginx-cover ]', script
        )

    def test_existing_profiles_keep_original_tcp_443_health_check(self):
        configs = [
            lightsail.V2NodeDeployConfig(
                api_host="https://panel.example.com",
                node_id=89,
                api_key="server-token",
                profile="xhttp-auto",
            ),
            lightsail.V2NodeDeployConfig(
                api_host="https://panel.example.com",
                node_id=90,
                api_key="server-token",
                profile="nginx-cover",
                fqdn="edge.example.com",
                cert_mode="http",
                xhttp_path="/edge",
            ),
        ]
        original_health_check = (
            "ss -H -ltn 2>/dev/null | awk '{print $4}' | grep -Fqx "
            '"$V2NODE_LISTEN_HOST:443"'
        )

        for config in configs:
            with self.subTest(profile=config.profile):
                script = lightsail.build_instance_user_data(
                    None,
                    None,
                    platform="LINUX_UNIX",
                    v2node_deploy=config,
                )
                self.assertIn(original_health_check, script)
                self.assertNotIn("V2NODE_LISTEN_PORT=", script)
                self.assertNotIn("V2NODE_TRANSPORT=", script)
                self.assertNotIn("ss -H -lun", script)


if __name__ == "__main__":
    unittest.main()
