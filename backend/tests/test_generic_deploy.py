import subprocess
import unittest

from app.services import lightsail, xiaov2board


def _build_script(profile: dict, *, fqdn: str | None = None) -> str:
    return lightsail.build_instance_user_data(
        None,
        None,
        platform="LINUX_UNIX",
        v2node_deploy=lightsail.V2NodeDeployConfig(
            api_host="https://panel.example.com",
            node_id=88,
            api_key="server-token",
            profile=profile["profile"],
            fqdn=fqdn,
            cert_mode=profile.get("cert_mode"),
            listen_port=profile["listen_port"],
            transport=profile["transport"],
            port_hopping=tuple(
                (int(start), int(end))
                for start, end in (profile.get("port_hopping") or ())
            ),
        ),
    )


def _hysteria_node(**overrides) -> dict:
    node = {
        "protocol": "hysteria2",
        "tls": 1,
        "listen_ip": "0.0.0.0",
        "port": 443,
        "server_port": 443,
        "network": "tcp",
        "up_mbps": 0,
        "down_mbps": 0,
        "tls_settings": {"cert_mode": "self", "allow_insecure": "1"},
    }
    node.update(overrides)
    return node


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
                "client_port": "8388",
                "port_hopping": [],
                "host": "",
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


class RealCertificateAndPortHoppingTest(unittest.TestCase):
    """Covert deployment: real certificates and a usable port-hopping range."""

    def test_acme_modes_wait_for_dns_before_installing_v2node(self):
        modes = {
            "http": {"cert_mode": "http", "server_name": "node.example.com"},
            "dns": {
                "cert_mode": "dns",
                "server_name": "node.example.com",
                "provider": "cloudflare",
                "dns_env": {"CF_Token": "x"},
            },
        }
        for mode, tls_settings in modes.items():
            with self.subTest(mode=mode):
                profile = xiaov2board.validate_auto_deploy_template(
                    _hysteria_node(tls_settings=tls_settings, host="node.example.com")
                )
                script = _build_script(profile, fqdn="node.example.com")
                self.assertIn("V2NODE_FQDN=node.example.com", script)
                self.assertIn("waiting for $V2NODE_FQDN to resolve", script)
                # The wait must precede the installer, or ACME runs before DNS is live.
                self.assertLess(
                    script.index("waiting for $V2NODE_FQDN to resolve"),
                    script.index("downloading official v2node installer"),
                )

    def test_self_signed_mode_has_no_dns_wait(self):
        profile = xiaov2board.validate_auto_deploy_template(_hysteria_node())
        script = _build_script(profile)
        self.assertNotIn("waiting for $V2NODE_FQDN to resolve", script)
        self.assertNotIn("V2NODE_FQDN=", script)

    def test_port_range_installs_idempotent_persistent_nat(self):
        profile = xiaov2board.validate_auto_deploy_template(
            _hysteria_node(port="50000-53000", server_port=50000)
        )
        self.assertEqual(profile["port_hopping"], [(50000, 53000)])
        script = _build_script(profile)
        self.assertIn("V2NODE_HOP_RANGES=50000:53000", script)
        # -C before -A keeps re-runs from stacking duplicate rules.
        self.assertIn("iptables -t nat -C PREROUTING", script)
        self.assertIn("iptables -t nat -A PREROUTING", script)
        # A systemd oneshot is what makes the rule survive a reboot.
        self.assertIn("lightsail-port-hopping.service", script)
        self.assertIn("systemctl enable --now lightsail-port-hopping.service", script)

    def test_single_port_installs_no_nat(self):
        profile = xiaov2board.validate_auto_deploy_template(_hysteria_node())
        self.assertEqual(profile["port_hopping"], [])
        script = _build_script(profile)
        self.assertNotIn("lightsail-port-hopping", script)
        self.assertNotIn("iptables", script)

    def test_port_hopping_rejected_for_tcp_protocols(self):
        with self.assertRaises(xiaov2board.Xiaov2boardError):
            xiaov2board.validate_auto_deploy_template(
                {
                    "protocol": "anytls",
                    "tls": 1,
                    "listen_ip": "0.0.0.0",
                    "port": "50000-53000",
                    "server_port": 50000,
                    "network": "tcp",
                    "tls_settings": {"cert_mode": "self"},
                }
            )

    def test_reality_and_nginx_cover_scripts_are_unchanged(self):
        """These two profiles are live; the new blocks must not leak into them."""
        reality = lightsail.build_instance_user_data(
            None,
            None,
            platform="LINUX_UNIX",
            v2node_deploy=lightsail.V2NodeDeployConfig(
                api_host="https://panel.example.com",
                node_id=5,
                api_key="server-token",
                profile="direct",
            ),
        )
        cover = lightsail.build_instance_user_data(
            None,
            None,
            platform="LINUX_UNIX",
            v2node_deploy=lightsail.V2NodeDeployConfig(
                api_host="https://panel.example.com",
                node_id=6,
                api_key="server-token",
                profile="nginx-cover",
                fqdn="cover.example.com",
                cert_mode="http",
                xhttp_path="/assets/app",
            ),
        )
        for script in (reality, cover):
            self.assertNotIn("lightsail-port-hopping", script)
            self.assertNotIn("waiting for $V2NODE_FQDN to resolve", script)
        self.assertIn("$V2NODE_LISTEN_HOST:443", reality)


if __name__ == "__main__":
    unittest.main()
