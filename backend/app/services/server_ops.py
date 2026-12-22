"""SSH-based maintenance for explicitly enrolled Linux servers."""
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import re
import shlex
import socket
import ssl

import asyncssh
from cryptography import x509

from app.services import remote_exec
from app.services.temporary_ssh_keys import keypair


def error(message):
    return remote_exec.RemoteExecError(message)


class PinnedHost(asyncssh.SSHClient):
    def __init__(self, expected):
        self.expected = expected
        self.observed = None

    def validate_host_public_key(self, host, addr, port, key):
        self.observed = key.get_fingerprint()
        return self.observed == self.expected


async def fingerprint(host, port):
    try:
        key = await asyncio.wait_for(asyncssh.get_server_host_key(host, port), 10)
    except (asyncssh.Error, OSError, TimeoutError, ValueError) as exc:
        raise error("无法读取 SSH 主机指纹，请检查地址、端口和网络。") from exc
    if key is None:
        raise error("SSH 服务未返回主机公钥。")
    return key.get_fingerprint()


@asynccontextmanager
async def connect(host, port, username, password, expected, access=None):
    verifier = PinnedHost(expected)
    try:
        conn = await asyncio.wait_for(asyncssh.connect(
            host, port=port, username=username, password=password,
            known_hosts=([], [], []), client_factory=lambda: verifier, agent_path=None,
            client_keys=[keypair(access)] if access else [],
            config=None, server_host_key_algs="default", login_timeout=12,
        ), 15)
    except asyncssh.HostKeyNotVerifiable as exc:
        raise error("SSH 主机指纹已变化。请核对设备身份并重新接入。") from exc
    except asyncssh.PermissionDenied as exc:
        raise error("SSH 认证失败，请检查账号、密码或 AWS 临时密钥。") from exc
    except (asyncssh.Error, OSError, TimeoutError) as exc:
        raise error("SSH 连接失败，请检查机器状态、端口及网络。") from exc
    async with conn:
        yield conn


async def read(conn, command):
    # Keep both streams moving and bound the amount the browser/controller receives.
    async with conn.create_process(command, encoding="utf-8", errors="replace") as proc:
        async def drain(reader):
            result = ""
            while chunk := await reader.read(4096):
                result = (result + chunk)[-50000:]
            return result
        async with asyncio.timeout(15):
            stdout, _ = await asyncio.gather(drain(proc.stdout), drain(proc.stderr))
            await proc.wait()
            return proc.exit_status, stdout.strip()


UNIT = re.compile(r"(?i)^v2(?:node|bx)(?:[@_.-][a-z0-9@_.\\-]+)?\.service$")
SECRET = re.compile(r"(?i)([\"']?(?:password|passwd|token|secret|authorization|private_?key|api_?key)[\"']?\s*[:=]\s*)(?:\"[^\"]*\"|'[^']*'|\S+)")


def clean_log(text):
    text = re.sub(r"-----BEGIN [^-]*PRIVATE KEY-----[\s\S]*?-----END [^-]*PRIVATE KEY-----", "[隐藏私钥]", text)
    text = re.sub(r"(?i)\b(?:https?|socks5?)://[^\s<>]+", "[隐藏链接]", text)
    text = re.sub(r"(?i)\bBearer\s+\S+", "Bearer [隐藏]", text)
    return SECRET.sub(r"\1[隐藏]", text)


def certificate(host, port, name):
    try:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        with socket.create_connection((host, port), timeout=5) as tcp:
            with context.wrap_socket(tcp, server_hostname=name) as channel:
                cert = x509.load_der_x509_certificate(channel.getpeercert(binary_form=True))
        expires = cert.not_valid_after_utc
        days = (expires - datetime.now(timezone.utc)).total_seconds() / 86400
        return {"status": "expired" if days <= 0 else "expiring" if days <= 14 else "valid",
                "expires_at": expires.isoformat(), "port": port, "name": name}
    except (OSError, ValueError):
        return {"status": "unverified", "port": port, "name": name}


async def diagnose(conn, host, tls_targets, include_logs):
    unit_status, units_text = await read(conn, "LC_ALL=C systemctl list-units --all --type=service --plain --no-legend 'v2node*' 'v2bx*' 'V2bX*' 'V2BX*'")
    unit_names = sorted({line.split()[0] for line in units_text.splitlines() if line.split() and UNIT.fullmatch(line.split()[0])})
    units = []
    for unit in unit_names[:16]:
        name = shlex.quote(unit)
        code, data = await read(conn, "LC_ALL=C systemctl show -p ActiveState -p SubState -p NRestarts -- " + name)
        info = dict(line.split("=", 1) for line in data.splitlines() if "=" in line)
        log_code, sample = await read(conn, "LC_ALL=C journalctl --quiet --no-pager -o short-iso -u " + name + " --since '15 min ago' -n 80")
        # An empty unprivileged journal is not proof of zero errors.
        groups = {
            "limit": r"\blimited\b|(?:connection|device|ip|rate|traffic).{0,30}\blimit\b|too many requests|限流|限额",
            "auth": r"authentication failed|permission denied|unauthorized|认证失败",
            "tls": r"tls handshake|x509|certificate.{0,40}(?:expired|invalid|failed|error)|证书.{0,30}(?:过期|失败|错误)",
            "oom": r"(?i)out of memory|oom.kill|oomkiller",
            "clock": r"(?i)clock skew|time drift|clock offset",
            "other": r"\b(error|fatal|panic|expired|failed)\b",
        }
        counts = dict.fromkeys(groups, 0)
        for line in sample.splitlines():
            for kind, pattern in groups.items():
                if re.search(pattern, line, re.I):
                    counts[kind] += 1
                    break
        units.append({"unit": unit, "state": info.get("ActiveState", "unknown") if code == 0 else "unknown",
                      "substate": info.get("SubState"), "restarts": info.get("NRestarts"),
                      "log_categories": counts if log_code == 0 and sample else None,
                      "log_matches": sum(counts.values()) if log_code == 0 and sample else None,
                      **({"log": clean_log(sample)} if include_logs and log_code == 0 else {})})
    _, bbr = await read(conn, "sysctl -n net.ipv4.tcp_congestion_control")
    _, listeners = await read(conn, "ss -lntu | head -n 81")
    certs = await asyncio.gather(*(asyncio.to_thread(certificate, host, target["port"], target["name"]) for target in tls_targets))
    return {"ssh": "ok", "units": units, "service_scan": "ok" if unit_status == 0 else "unavailable",
            "bbr": bbr, "certificates": certs, **({"listeners": listeners} if include_logs else {})}


BBR_SCRIPT = """set -eu
file=/etc/sysctl.d/99-nodekeeper-bbr.conf
previous=$(sysctl -n net.ipv4.tcp_congestion_control)
if ! sysctl -n net.ipv4.tcp_available_congestion_control | grep -qw bbr; then
    modprobe tcp_bbr
fi
sysctl -n net.ipv4.tcp_available_congestion_control | grep -qw bbr
if [ -e "$file" ]; then
    [ ! -L "$file" ] && [ "$(cat "$file")" = 'net.ipv4.tcp_congestion_control = bbr' ] || exit 20
fi
tmp=$(mktemp /etc/sysctl.d/.nodekeeper-bbr.XXXXXX)
trap 'rm -f "$tmp"' EXIT
printf '%s\n' 'net.ipv4.tcp_congestion_control = bbr' > "$tmp"
chmod 644 "$tmp"
if sysctl -w net.ipv4.tcp_congestion_control=bbr >/dev/null &&
   [ "$(sysctl -n net.ipv4.tcp_congestion_control)" = bbr ] &&
   mv -f "$tmp" "$file"; then
    printf '%s\n' BBR_OK
else
    sysctl -w "net.ipv4.tcp_congestion_control=$previous" >/dev/null || true
    exit 21
fi
"""


async def enable_bbr(conn):
    _, uid = await read(conn, "id -u")
    prefix = "" if uid == "0" else "sudo -n "
    code, result = await read(conn, prefix + "sh -c " + shlex.quote(BBR_SCRIPT))
    if code != 0 or result != "BBR_OK":
        raise error("BBR 未确认启用，请检查内核、现有配置及 root／免密码 sudo 权限。")
    return {"bbr": "bbr"}

