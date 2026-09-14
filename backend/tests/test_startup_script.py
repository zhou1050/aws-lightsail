import base64
import re
import subprocess
import unittest

from app.services.lightsail import (
    LightsailError,
    V2NodeDeployConfig,
    build_instance_user_data,
)


class StartupScriptTest(unittest.TestCase):
    def test_network_tuning_alone_generates_user_data(self):
        result = build_instance_user_data(
            None,
            None,
            platform="LINUX_UNIX",
            enable_network_tuning=True,
        )

        self.assertIsNotNone(result)
        self.assertIn("net.ipv4.tcp_congestion_control=bbr", result)
        self.assertIn("/var/log/lightsail-tuning.log", result)

    def test_disabled_network_tuning_does_not_add_sysctl_content(self):
        result = build_instance_user_data(
            None,
            "echo ready",
            platform="LINUX_UNIX",
            enable_network_tuning=False,
        )

        self.assertNotIn("99-lightsail-proxy.conf", result)
        self.assertNotIn("tcp_congestion_control=bbr", result)

    def test_network_tuning_rejects_windows(self):
        with self.assertRaisesRegex(LightsailError, "网络优化仅支持 Linux 实例"):
            build_instance_user_data(
                None,
                None,
                platform="WINDOWS",
                enable_network_tuning=True,
            )

    def test_network_tuning_precedes_v2node_and_stays_under_limit(self):
        result = build_instance_user_data(
            None,
            None,
            platform="LINUX_UNIX",
            v2node_deploy=V2NodeDeployConfig(
                api_host="https://panel.example.com",
                node_id=44,
                api_key="server-token-value",
            ),
            enable_network_tuning=True,
        )

        self.assertLess(
            result.index("net.ipv4.tcp_congestion_control=bbr"),
            result.index("downloading official v2node installer"),
        )
        self.assertIn("/var/log/lightsail-v2node-deploy.log", result)
        self.assertLess(len(result.encode("utf-8")), 16000)

    def test_linux_once_combines_password_and_custom_script(self):
        result = build_instance_user_data(
            "safe-password-123",
            "#!/bin/bash\necho ready > /tmp/ready",
            "once",
            platform="LINUX_UNIX",
        )
        self.assertTrue(result.startswith("#!/bin/bash"))
        self.assertIn("chpasswd", result)
        self.assertIn("echo ready > /tmp/ready", result)

    def test_linux_every_boot_installs_systemd_service(self):
        result = build_instance_user_data(
            None,
            "echo booted >> /var/log/custom-boot.log",
            "every_boot",
            platform="LINUX_UNIX",
        )
        self.assertIn("lightsail-custom-boot.service", result)
        encoded = re.search(r"printf '%s' '([^']+)' \| base64 -d", result).group(1)
        self.assertEqual(
            base64.b64decode(encoded).decode(),
            "echo booted >> /var/log/custom-boot.log\n",
        )

    def test_windows_rejects_every_boot_mode(self):
        with self.assertRaises(LightsailError):
            build_instance_user_data(
                None,
                "Write-Output ready",
                "every_boot",
                platform="WINDOWS",
            )

    def test_v2node_agent_script_is_noninteractive_and_has_bounded_wait(self):
        result = build_instance_user_data(
            None,
            None,
            platform="LINUX_UNIX",
            v2node_deploy=V2NodeDeployConfig(
                api_host="https://panel.example.com/",
                node_id=44,
                api_key="server-token-value",
            ),
        )

        self.assertIn(
            "https://raw.githubusercontent.com/wyx2685/v2node/master/script/install.sh",
            result,
        )
        self.assertIn('--api-host "$V2NODE_API_HOST"', result)
        self.assertIn('--node-id "$V2NODE_NODE_ID"', result)
        self.assertIn('--api-key "$V2NODE_API_KEY"', result)
        self.assertIn("V2NODE_NODE_ID=44", result)
        self.assertIn("server-token-value", result)
        self.assertIn('while [ "$attempt" -lt 60 ]', result)
        self.assertIn("V2NODE_LISTEN_HOST=0.0.0.0", result)
        self.assertNotIn("read -p", result)
        self.assertNotIn("read -rp", result)
        subprocess.run(
            ["bash", "-n"],
            input=result,
            text=True,
            capture_output=True,
            check=True,
        )

    def test_nginx_cover_script_preserves_loopback_boundary_and_waits_for_cert(self):
        result = build_instance_user_data(
            None,
            None,
            platform="LINUX_UNIX",
            v2node_deploy=V2NodeDeployConfig(
                api_host="https://panel.example.com",
                node_id=45,
                api_key="server-token-value",
                profile="nginx-cover",
                fqdn="edge.example.com",
                cert_mode="http",
                xhttp_path="/edge/stream",
                cert_file="/etc/v2node/{domain}.cer",
                key_file="/etc/v2node/{domain}.key",
            ),
        )

        self.assertIn("V2NODE_LISTEN_HOST=127.0.0.1", result)
        self.assertIn("HTTP-01 requires free port 80 before v2node installation", result)
        self.assertIn("dig +short A", result)
        self.assertIn("-checkhost", result)
        self.assertIn("sha256sum", result)
        self.assertLess(result.index("validated certificate"), result.index("install -y -qq nginx"))
        self.assertIn("0\\.0\\.0\\.0:443", result)
        self.assertIn("\\[::\\]:443", result)
        self.assertIn("proxy_pass https://127.0.0.1:443", result)
        self.assertIn("proxy_set_header X-V2Node-Proxy 1", result)
        self.assertIn("proxy_set_header X-Forwarded-For \\$remote_addr", result)
        self.assertIn("v2node-nginx-cert-sync.timer", result)
        self.assertIn("v2node was left intact", result)
        self.assertNotIn("read -p", result)
        subprocess.run(
            ["bash", "-n"],
            input=result,
            text=True,
            capture_output=True,
            check=True,
        )

    def test_nginx_cover_dns_mode_uses_panel_certificate_issuance(self):
        result = build_instance_user_data(
            None,
            None,
            platform="LINUX_UNIX",
            v2node_deploy=V2NodeDeployConfig(
                api_host="https://panel.example.com",
                node_id=46,
                api_key="server-token-value",
                profile="nginx-cover",
                fqdn="edge-dns.example.com",
                cert_mode="dns",
                xhttp_path="/dns-edge",
            ),
        )

        self.assertIn("V2NODE_CERT_MODE=dns", result)
        self.assertIn("provider credentials stored in the panel", result)
        self.assertIn("waiting for A record for client reachability", result)

    def test_v2node_agent_rejects_windows(self):
        with self.assertRaises(LightsailError):
            build_instance_user_data(
                None,
                None,
                platform="WINDOWS",
                v2node_deploy=V2NodeDeployConfig(
                    api_host="https://panel.example.com",
                    node_id=44,
                    api_key="server-token-value",
                ),
            )


if __name__ == "__main__":
    unittest.main()
