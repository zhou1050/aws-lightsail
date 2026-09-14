"""Lightsail boto3 封装。所有调用使用调用方传入的用户密钥，不用环境默认凭证。"""

from __future__ import annotations

import base64
import logging
import re
import shlex
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

logger = logging.getLogger(__name__)

AWS_CLIENT_CONFIG = Config(
    connect_timeout=4,
    read_timeout=12,
    retries={"mode": "adaptive", "total_max_attempts": 3},
    max_pool_connections=20,
    tcp_keepalive=True,
)


class LightsailError(Exception):
    def __init__(self, message: str, code: str | None = None):
        super().__init__(message)
        self.message = message
        self.code = code


@dataclass(frozen=True)
class V2NodeDeployConfig:
    api_host: str
    node_id: int
    api_key: str = field(repr=False)
    profile: str = "direct"
    fqdn: str | None = None
    cert_mode: str | None = None
    xhttp_path: str | None = None
    cert_file: str | None = None
    key_file: str | None = None
    listen_port: int = 443
    transport: str = "tcp"
    # Client-facing port range for hysteria2/tuic port hopping, as (start, end) pairs.
    # The listener still binds listen_port, so the box needs UDP NAT covering the range.
    port_hopping: tuple[tuple[int, int], ...] = ()


def make_client(access_key_id: str, secret_access_key: str, region: str = "us-east-1"):
    return boto3.client(
        "lightsail",
        region_name=region,
        aws_access_key_id=access_key_id,
        aws_secret_access_key=secret_access_key,
        config=AWS_CLIENT_CONFIG,
    )


def make_service_quotas_client(
    access_key_id: str, secret_access_key: str, region: str = "us-east-1"
):
    return boto3.client(
        "service-quotas",
        region_name=region,
        aws_access_key_id=access_key_id,
        aws_secret_access_key=secret_access_key,
        config=AWS_CLIENT_CONFIG,
    )


# Lightsail Service Quotas（按 Region 生效；Instances 配额单位是 vCPU）
# 文档: https://docs.aws.amazon.com/general/latest/gr/lightsail.html
LIGHTSAIL_QUOTA_INSTANCES_VCPU = "L-4259AF9B"
LIGHTSAIL_QUOTA_STATIC_IPS = "L-BBF0F260"


def format_vcpu_tier_label(vcpu: float | int | None) -> str | None:
    """将 vCPU 配额格式化为社区常用的 5V / 8V / 32V 标签。"""
    if vcpu is None:
        return None
    try:
        n = float(vcpu)
    except (TypeError, ValueError):
        return None
    if n <= 0:
        return None
    if abs(n - round(n)) < 1e-6:
        return f"{int(round(n))}V"
    return f"{n:g}V"


def get_lightsail_account_quotas(
    access_key_id: str,
    secret_access_key: str,
    region: str = "us-east-1",
    include_usage: bool = True,
) -> dict[str, Any]:
    """
    读取账号 Lightsail 配额（主要是每 Region 最大 vCPU，即常说的 5V/8V/32V）。

    使用 AWS Service Quotas API（非 Lightsail 自带 API）。
    部分新账号/受限账号可能查不到可调整配额，此时 vcpu_quota 为 null。
    """
    result: dict[str, Any] = {
        "region": region,
        "vcpu_quota": None,
        "vcpu_tier": None,
        "static_ip_quota": None,
        "used_vcpu": None,
        "used_instance_count": None,
        "remaining_vcpu": None,
        "quotas": [],
        "message": None,
        "error": None,
    }
    try:
        sq = make_service_quotas_client(access_key_id, secret_access_key, region)

        def _get_quota(code: str) -> float | None:
            try:
                resp = sq.get_service_quota(ServiceCode="lightsail", QuotaCode=code)
                q = resp.get("Quota") or {}
                val = q.get("Value")
                return float(val) if val is not None else None
            except ClientError as exc:
                code_name = exc.response.get("Error", {}).get("Code", "")
                # 配额未开通 / 无权限时降级为 list 扫描
                if code_name in {
                    "NoSuchResourceException",
                    "AccessDeniedException",
                    "AccessDenied",
                    "UnrecognizedClientException",
                }:
                    return None
                raise

        vcpu = _get_quota(LIGHTSAIL_QUOTA_INSTANCES_VCPU)
        static_ips = _get_quota(LIGHTSAIL_QUOTA_STATIC_IPS)

        # 若单项失败，尝试 list_service_quotas 兜底
        if vcpu is None or static_ips is None:
            try:
                page_token = None
                while True:
                    kwargs: dict[str, Any] = {"ServiceCode": "lightsail"}
                    if page_token:
                        kwargs["NextToken"] = page_token
                    resp = sq.list_service_quotas(**kwargs)
                    for q in resp.get("Quotas", []) or []:
                        result["quotas"].append(
                            {
                                "name": q.get("QuotaName"),
                                "code": q.get("QuotaCode"),
                                "value": q.get("Value"),
                                "adjustable": q.get("Adjustable"),
                                "unit": q.get("Unit"),
                            }
                        )
                        qc = q.get("QuotaCode")
                        if qc == LIGHTSAIL_QUOTA_INSTANCES_VCPU and vcpu is None and q.get("Value") is not None:
                            vcpu = float(q["Value"])
                        if qc == LIGHTSAIL_QUOTA_STATIC_IPS and static_ips is None and q.get("Value") is not None:
                            static_ips = float(q["Value"])
                    page_token = resp.get("NextToken")
                    if not page_token:
                        break
            except ClientError as exc:
                err = exc.response.get("Error", {})
                result["error"] = f"{err.get('Code')}: {err.get('Message')}"
                logger.warning("list_service_quotas 失败: %s", result["error"])

        result["vcpu_quota"] = vcpu
        result["vcpu_tier"] = format_vcpu_tier_label(vcpu)
        result["static_ip_quota"] = static_ips

        if vcpu is None and not result["error"]:
            result["message"] = (
                "未能读取 Lightsail Instances(vCPU) 配额，"
                "Service Quotas 可能对该账号显示为 Not available，需通过账单支持工单提额。"
            )
        elif vcpu is not None:
            result["message"] = (
                f"Lightsail 每 Region 实例配额约 {result['vcpu_tier']}（{int(vcpu) if vcpu == int(vcpu) else vcpu} vCPU）。"
                " 配额按 Region 计算；创建实例时按套餐 vCPU 占用。"
            )

        if include_usage:
            try:
                usage = _sum_vcpu_usage_in_region(access_key_id, secret_access_key, region)
                result["used_vcpu"] = usage["used_vcpu"]
                result["used_instance_count"] = usage["instance_count"]
                if vcpu is not None:
                    result["remaining_vcpu"] = max(0.0, float(vcpu) - float(usage["used_vcpu"]))
            except Exception as exc:  # noqa: BLE001
                logger.warning("统计 vCPU 用量失败: %s", exc)

        return result
    except Exception as exc:  # noqa: BLE001
        try:
            _raise_from_aws(exc)
        except LightsailError as le:
            result["error"] = le.message
            result["message"] = f"配额查询失败: {le.message}"
            return result
        result["error"] = str(exc)
        result["message"] = f"配额查询失败: {exc}"
        return result


def _sum_vcpu_usage_in_region(
    access_key_id: str, secret_access_key: str, region: str
) -> dict[str, Any]:
    """按当前 Region 已有实例估算占用的 vCPU（用 bundle 的 cpuCount）。"""
    client = make_client(access_key_id, secret_access_key, region)
    instances = _paginate_instances(client)
    # bundle_id -> cpu
    cpu_by_bundle: dict[str, int] = {}
    try:
        page_token = None
        while True:
            kwargs: dict[str, Any] = {}
            if page_token:
                kwargs["pageToken"] = page_token
            resp = client.get_bundles(**kwargs)
            for b in resp.get("bundles", []) or []:
                bid = b.get("bundleId")
                if bid and b.get("cpuCount") is not None:
                    cpu_by_bundle[bid] = int(b["cpuCount"])
            page_token = resp.get("nextPageToken")
            if not page_token:
                break
    except Exception:  # noqa: BLE001
        logger.exception("get_bundles 失败，用量按 1 vCPU/实例估算")

    used = 0
    for inst in instances:
        bid = inst.get("bundleId") or ""
        used += cpu_by_bundle.get(bid, 1)
    return {"used_vcpu": used, "instance_count": len(instances)}


def _raise_from_aws(exc: Exception) -> None:
    if isinstance(exc, ClientError):
        err = exc.response.get("Error", {})
        code = err.get("Code", "ClientError")
        msg = err.get("Message", str(exc))
        raise LightsailError(f"AWS 错误 [{code}]: {msg}", code=code) from exc
    if isinstance(exc, BotoCoreError):
        raise LightsailError(f"AWS 连接错误: {exc}") from exc
    raise LightsailError(str(exc)) from exc


def validate_credentials(access_key_id: str, secret_access_key: str) -> None:
    try:
        client = make_client(access_key_id, secret_access_key, "us-east-1")
        client.get_regions(includeAvailabilityZones=False)
    except Exception as exc:  # noqa: BLE001
        _raise_from_aws(exc)


def get_regions(access_key_id: str, secret_access_key: str) -> list[dict[str, Any]]:
    try:
        client = make_client(access_key_id, secret_access_key, "us-east-1")
        resp = client.get_regions(includeAvailabilityZones=True)
        regions = []
        for r in resp.get("regions", []):
            if not r.get("name"):
                continue
            regions.append(
                {
                    "name": r["name"],
                    "display_name": r.get("displayName") or r["name"],
                    "continent_code": r.get("continentCode"),
                    "availability_zones": [
                        az.get("zoneName")
                        for az in r.get("availabilityZones", [])
                        if az.get("zoneName") and az.get("state") == "available"
                    ],
                }
            )
        return regions
    except Exception as exc:  # noqa: BLE001
        _raise_from_aws(exc)
        return []


def get_blueprints(access_key_id: str, secret_access_key: str, region: str) -> list[dict[str, Any]]:
    try:
        client = make_client(access_key_id, secret_access_key, region)
        items: list[dict[str, Any]] = []
        page_token = None
        while True:
            kwargs = {}
            if page_token:
                kwargs["pageToken"] = page_token
            resp = client.get_blueprints(**kwargs)
            for b in resp.get("blueprints", []):
                blueprint_id = b.get("blueprintId") or ""
                version = b.get("version") or ""
                # 部分蓝图 version 为空时，从 id 中兜底解析，如 ubuntu_22_04 / debian_12
                if not version and blueprint_id:
                    # 常见形态: name_major_minor 或 name_major
                    parts = blueprint_id.replace("-", "_").split("_")
                    ver_parts = [p for p in parts[1:] if p.isdigit() or (p.replace(".", "", 1).isdigit())]
                    if ver_parts:
                        version = ".".join(ver_parts)
                items.append(
                    {
                        "blueprint_id": blueprint_id,
                        "name": b.get("name") or blueprint_id,
                        "group": b.get("group"),
                        "type": b.get("type"),
                        "platform": b.get("platform"),
                        "version": version or None,
                        "is_active": bool(b.get("isActive", True)),
                    }
                )
            page_token = resp.get("nextPageToken")
            if not page_token:
                break
        return items
    except Exception as exc:  # noqa: BLE001
        _raise_from_aws(exc)
        return []


def get_bundles(access_key_id: str, secret_access_key: str, region: str) -> list[dict[str, Any]]:
    try:
        client = make_client(access_key_id, secret_access_key, region)
        items: list[dict[str, Any]] = []
        page_token = None
        while True:
            kwargs = {}
            if page_token:
                kwargs["pageToken"] = page_token
            resp = client.get_bundles(**kwargs)
            for b in resp.get("bundles", []):
                items.append(
                    {
                        "bundle_id": b.get("bundleId"),
                        "name": b.get("name") or b.get("bundleId"),
                        "price": b.get("price"),
                        "cpu_count": b.get("cpuCount"),
                        "ram_size_in_gb": b.get("ramSizeInGb"),
                        "disk_size_in_gb": b.get("diskSizeInGb"),
                        "transfer_per_month_in_gb": b.get("transferPerMonthInGb"),
                        "power": b.get("power"),
                        "is_active": bool(b.get("isActive", True)),
                        "supported_platforms": b.get("supportedPlatforms") or [],
                    }
                )
            page_token = resp.get("nextPageToken")
            if not page_token:
                break
        return items
    except Exception as exc:  # noqa: BLE001
        _raise_from_aws(exc)
        return []


def _paginate_instances(client) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    page_token = None
    while True:
        kwargs = {}
        if page_token:
            kwargs["pageToken"] = page_token
        resp = client.get_instances(**kwargs)
        items.extend(resp.get("instances", []))
        page_token = resp.get("nextPageToken")
        if not page_token:
            break
    return items


def _paginate_static_ips(client) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    page_token = None
    while True:
        kwargs = {}
        if page_token:
            kwargs["pageToken"] = page_token
        resp = client.get_static_ips(**kwargs)
        items.extend(resp.get("staticIps", []))
        page_token = resp.get("nextPageToken")
        if not page_token:
            break
    return items


def list_instances_in_region(
    access_key_id: str, secret_access_key: str, region: str
) -> list[dict[str, Any]]:
    try:
        client = make_client(access_key_id, secret_access_key, region)
        instances = _paginate_instances(client)
        static_ips = _paginate_static_ips(client)
        attached_map: dict[str, dict[str, Any]] = {}
        for sip in static_ips:
            if sip.get("isAttached") and sip.get("attachedTo"):
                attached_map[sip["attachedTo"]] = sip

        result = []
        for inst in instances:
            name = inst.get("name") or ""
            sip = attached_map.get(name)
            state = (inst.get("state") or {}).get("name") or "unknown"
            loc = inst.get("location") or {}
            created = inst.get("createdAt")
            if isinstance(created, datetime) and created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            result.append(
                {
                    "name": name,
                    "region": loc.get("regionName") or region,
                    "availability_zone": loc.get("availabilityZone"),
                    "state": state,
                    "public_ip": inst.get("publicIpAddress"),
                    "private_ip": inst.get("privateIpAddress"),
                    "blueprint_id": inst.get("blueprintId"),
                    "blueprint_name": inst.get("blueprintName"),
                    "bundle_id": inst.get("bundleId"),
                    "is_static_ip": bool(inst.get("isStaticIp") or sip),
                    "static_ip_name": sip.get("name") if sip else None,
                    "created_at": created,
                }
            )
        return result
    except Exception as exc:  # noqa: BLE001
        _raise_from_aws(exc)
        return []


def get_instance(
    access_key_id: str, secret_access_key: str, region: str, name: str
) -> dict[str, Any]:
    try:
        client = make_client(access_key_id, secret_access_key, region)
        inst = client.get_instance(instanceName=name).get("instance") or {}
        static_ips = _paginate_static_ips(client)
        sip = next(
            (s for s in static_ips if s.get("isAttached") and s.get("attachedTo") == name),
            None,
        )
        state = (inst.get("state") or {}).get("name") or "unknown"
        loc = inst.get("location") or {}
        created = inst.get("createdAt")
        if isinstance(created, datetime) and created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        return {
            "name": inst.get("name") or name,
            "region": loc.get("regionName") or region,
            "availability_zone": loc.get("availabilityZone"),
            "state": state,
            "public_ip": inst.get("publicIpAddress"),
            "private_ip": inst.get("privateIpAddress"),
            "blueprint_id": inst.get("blueprintId"),
            "blueprint_name": inst.get("blueprintName"),
            "bundle_id": inst.get("bundleId"),
            "is_static_ip": bool(inst.get("isStaticIp") or sip),
            "static_ip_name": sip.get("name") if sip else None,
            "created_at": created,
        }
    except Exception as exc:  # noqa: BLE001
        _raise_from_aws(exc)
        return {}


def _is_windows_platform(platform: str | None, blueprint_id: str | None = None) -> bool:
    p = (platform or "").strip().upper()
    if p in {"WINDOWS", "WIN", "WINDOWS_SERVER"}:
        return True
    if p in {"LINUX", "LINUX_UNIX", "UNIX"}:
        return False
    bp = (blueprint_id or "").lower()
    return "windows" in bp or bp.startswith("win_")


def _validate_instance_password(password: str, *, windows: bool) -> None:
    if not password or len(password) < 8 or len(password) > 64:
        raise LightsailError("自定义密码长度需为 8-64 位", code="InvalidPassword")
    if password != password.strip() or re.search(r"[\x00-\x1f\x7f]", password):
        raise LightsailError("自定义密码不能包含首尾空格或控制字符", code="InvalidPassword")
    if windows and any(ch in password for ch in ['"', "'", "`"]):
        raise LightsailError("Windows 密码请勿包含引号或反引号", code="InvalidPassword")


def build_password_user_data(
    password: str,
    platform: str | None = None,
    blueprint_id: str | None = None,
) -> str:
    """生成创建实例时注入的 userData，用于设置自定义登录密码。"""
    windows = _is_windows_platform(platform, blueprint_id)
    _validate_instance_password(password, windows=windows)
    if windows:
        # Lightsail Windows userData 为 PowerShell；单引号字符串内把 ' 变成 ''
        escaped = password.replace("'", "''")
        return (
            f"net user Administrator '{escaped}'\n"
            "try {\n"
            "  $u = Get-LocalUser -Name 'Administrator' -ErrorAction SilentlyContinue\n"
            "  if ($u -and -not $u.Enabled) { Enable-LocalUser -Name 'Administrator' }\n"
            "} catch {}\n"
        )

    # Linux：base64 传参，避免 shell 转义问题；为常见默认用户与 root 设置密码并开启 SSH 密码登录
    b64 = base64.b64encode(password.encode("utf-8")).decode("ascii")
    return (
        "#!/bin/bash\n"
        "set +e\n"
        f"PASS=$(printf '%s' '{b64}' | base64 -d 2>/dev/null || echo '{b64}' | base64 -d)\n"
        'if [ -z "$PASS" ]; then\n'
        "  exit 0\n"
        "fi\n"
        "for u in ubuntu admin debian ec2-user bitnami centos rocky almalinux fedora; do\n"
        '  if id "$u" >/dev/null 2>&1; then\n'
        '    echo "$u:$PASS" | chpasswd\n'
        "  fi\n"
        "done\n"
        'echo "root:$PASS" | chpasswd\n'
        "if [ -d /etc/ssh/sshd_config.d ]; then\n"
        "  cat > /etc/ssh/sshd_config.d/99-custom-password-auth.conf <<'EOF'\n"
        "PasswordAuthentication yes\n"
        "PermitRootLogin yes\n"
        "KbdInteractiveAuthentication yes\n"
        "EOF\n"
        "fi\n"
        "if [ -f /etc/ssh/sshd_config ]; then\n"
        "  sed -i 's/^#\\?PasswordAuthentication.*/PasswordAuthentication yes/' /etc/ssh/sshd_config\n"
        "  sed -i 's/^#\\?PermitRootLogin.*/PermitRootLogin yes/' /etc/ssh/sshd_config\n"
        "  sed -i 's/^#\\?ChallengeResponseAuthentication.*/ChallengeResponseAuthentication yes/' /etc/ssh/sshd_config\n"
        "  sed -i 's/^#\\?KbdInteractiveAuthentication.*/KbdInteractiveAuthentication yes/' /etc/ssh/sshd_config\n"
        "fi\n"
        "systemctl restart sshd 2>/dev/null || systemctl restart ssh 2>/dev/null || service ssh restart 2>/dev/null || service sshd restart 2>/dev/null || true\n"
    )


def _nginx_cover_user_data(config: V2NodeDeployConfig) -> str:
    if (
        not config.fqdn
        or config.cert_mode not in {"dns", "http"}
        or not config.xhttp_path
    ):
        raise LightsailError("Nginx 掩护自动部署参数不完整", code="InvalidUserData")
    fqdn = shlex.quote(config.fqdn)
    cert_mode = shlex.quote(config.cert_mode)
    xhttp_path = shlex.quote(config.xhttp_path)
    cert_file = shlex.quote(
        config.cert_file or f"/etc/v2node/vless{int(config.node_id)}.cer"
    )
    key_file = shlex.quote(
        config.key_file or f"/etc/v2node/vless{int(config.node_id)}.key"
    )
    return (
        "\n# unattended v2node + local Nginx cover deployment\n"
        f"V2NODE_FQDN={fqdn}\n"
        f"V2NODE_CERT_MODE={cert_mode}\n"
        f"V2NODE_XHTTP_PATH={xhttp_path}\n"
        f"V2NODE_CERT_FILE={cert_file}\n"
        f"V2NODE_KEY_FILE={key_file}\n"
        "nginx_cover_log() { echo \"[$(date -Is)] $*\"; }\n"
        "valid_cert_pair() {\n"
        "  [ -s \"$1\" ] && [ -s \"$2\" ] || return 1\n"
        "  openssl x509 -in \"$1\" -noout >/dev/null 2>&1 || return 1\n"
        "  openssl x509 -in \"$1\" -checkend 0 -noout >/dev/null 2>&1 || return 1\n"
        "  openssl x509 -in \"$1\" -checkhost \"$V2NODE_FQDN\" -noout >/dev/null 2>&1 || return 1\n"
        "  cph=$(openssl x509 -in \"$1\" -pubkey -noout 2>/dev/null | openssl pkey -pubin -outform DER 2>/dev/null | sha256sum | awk '{print $1}')\n"
        "  kph=$(openssl pkey -in \"$2\" -pubout -outform DER 2>/dev/null | sha256sum | awk '{print $1}')\n"
        "  [ -n \"$cph\" ] && [ \"$cph\" = \"$kph\" ]\n"
        "}\n"
        "deploy_nginx_cover() {\n"
        "  nginx_cover_log \"starting Nginx cover profile (cert_mode=$V2NODE_CERT_MODE)\"\n"
        "  case \"$V2NODE_CERT_MODE\" in\n"
        "    http) nginx_cover_log 'HTTP-01 mode: port 80 was preflighted before agent install; Nginx stays uninstalled until the certificate exists';;\n"
        "    dns) nginx_cover_log 'DNS mode: certificate issuance uses the provider credentials stored in the panel; waiting for A record for client reachability';;\n"
        "    *) nginx_cover_log 'unsupported certificate mode'; return 1;;\n"
        "  esac\n"
        "  if ! command -v apt-get >/dev/null 2>&1; then nginx_cover_log 'only apt-based Linux images are supported'; return 1; fi\n"
        "  DEBIAN_FRONTEND=noninteractive apt-get update -qq || return 1\n"
        "  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq dnsutils openssl curl ca-certificates iproute2 >/dev/null || return 1\n"
        "  public_ip=''\n"
        "  attempt=0\n"
        "  while [ \"$attempt\" -lt 120 ]; do\n"
        "    public_ip=$(curl -fsS --max-time 3 http://169.254.169.254/latest/meta-data/public-ipv4 2>/dev/null || true)\n"
        "    resolved=$(dig +short A \"$V2NODE_FQDN\" 2>/dev/null | sed 's/\\.$//' | grep -Fx \"$public_ip\" | head -n1)\n"
        "    if [ -n \"$public_ip\" ] && [ \"$resolved\" = \"$public_ip\" ]; then break; fi\n"
        "    attempt=$((attempt + 1)); sleep 5\n"
        "  done\n"
        "  if [ -z \"$public_ip\" ] || [ -z \"$resolved\" ]; then nginx_cover_log \"DNS did not resolve $V2NODE_FQDN to this instance before timeout\"; return 1; fi\n"
        "  nginx_cover_log \"DNS now points $V2NODE_FQDN to $public_ip\"\n"
        "  cert=${V2NODE_CERT_FILE//\\{domain\\}/$V2NODE_FQDN}\n"
        "  key=${V2NODE_KEY_FILE//\\{domain\\}/$V2NODE_FQDN}\n"
        "  attempt=0\n"
        "  while [ \"$attempt\" -lt 180 ]; do\n"
        "    if valid_cert_pair \"$cert\" \"$key\"; then break; fi\n"
        "    found=''\n"
        "    for candidate in $(find /etc/v2node -maxdepth 1 -type f -name 'vless*.cer' -printf '%T@ %p\\n' 2>/dev/null | sort -rn | awk '{print $2}'); do\n"
        "      candidate_key=${candidate%.cer}.key\n"
        "      if valid_cert_pair \"$candidate\" \"$candidate_key\"; then cert=$candidate; key=$candidate_key; found=1; break; fi\n"
        "    done\n"
        "    [ -n \"$found\" ] && break\n"
        "    attempt=$((attempt + 1)); sleep 5\n"
        "  done\n"
        "  if ! valid_cert_pair \"$cert\" \"$key\"; then nginx_cover_log \"no valid certificate/key pair appeared (cert_mode=$V2NODE_CERT_MODE)\"; return 1; fi\n"
        "  nginx_cover_log \"validated certificate $cert before installing Nginx\"\n"
        "  if ! DEBIAN_FRONTEND=noninteractive apt-get install -y -qq nginx jq >/dev/null; then nginx_cover_log 'Nginx installation failed; v2node left untouched'; return 1; fi\n"
        "  if ! systemctl is-active --quiet v2node 2>/dev/null || ! ss -H -ltn 2>/dev/null | awk '{print $4}' | grep -qx '127.0.0.1:443'; then nginx_cover_log 'v2node is not listening on 127.0.0.1:443'; return 1; fi\n"
        "  listeners=$(ss -H -ltn 2>/dev/null | awk '$4 ~ /:443$/ {print $4}' | grep -v '^127\\.0\\.0\\.1:443$' || true)\n"
        "  if [ -n \"$listeners\" ]; then nginx_cover_log \"port 443 has unexpected listeners: $listeners\"; return 1; fi\n"
        "  if nginx -T 2>&1 | grep -E '^[[:space:]]*listen[[:space:]]+' | grep -E '(^|[[:space:]])(443|0\\.0\\.0\\.0:443|\\*:443|\\[::\\]:443)([[:space:];]|$)' >/dev/null; then nginx_cover_log 'existing Nginx configuration contains wildcard 443'; return 1; fi\n"
        "  addresses=$(ip -o addr show up scope global | awk '$3 ~ /^inet/ && $2 !~ /^(lo|docker|veth|br-|virbr|cni)/ {sub(/\\/.*/,\"\",$4); print $3\" \"$4}')\n"
        "  if [ -z \"$addresses\" ]; then nginx_cover_log 'no eligible real interface address found'; return 1; fi\n"
        "  while read -r family address; do\n"
        "    [ -n \"$address\" ] || continue\n"
        "    listen_address=$address:443; [ \"$family\" = inet6 ] && listen_address=[$address]:443\n"
        "    if ss -H -ltn 2>/dev/null | awk '{print $4}' | grep -Fqx \"$listen_address\"; then nginx_cover_log \"$listen_address is occupied\"; return 1; fi\n"
        "  done <<EOF_ADDRS\n$addresses\nEOF_ADDRS\n"
        "  install -d -m 0750 /etc/nginx/v2node-certs /var/www/v2node-cover/assets /var/www/v2node-cover/about /var/www/v2node-cover/help /var/www/v2node-cover/api/status\n"
        "  install -m 0644 \"$cert\" /etc/nginx/v2node-certs/site.crt\n"
        "  install -m 0600 \"$key\" /etc/nginx/v2node-certs/site.key\n"
        "  printf \"SOURCE_CERT=%q\\nSOURCE_KEY=%q\\nFQDN=%q\\n\" \"$cert\" \"$key\" \"$V2NODE_FQDN\" >/etc/nginx/v2node-certs/source.env\n"
        "  cat >/usr/local/sbin/sync-v2node-nginx-cert <<'EOF_SYNC'\n#!/bin/bash\nset -u\n. /etc/nginx/v2node-certs/source.env\nD=/etc/nginx/v2node-certs\nif cmp -s \"$SOURCE_CERT\" \"$D/site.crt\" && cmp -s \"$SOURCE_KEY\" \"$D/site.key\"; then exit 0; fi\nopenssl x509 -in \"$SOURCE_CERT\" -checkend 0 -noout >/dev/null 2>&1 || exit 1\nopenssl x509 -in \"$SOURCE_CERT\" -checkhost \"$FQDN\" -noout >/dev/null 2>&1 || exit 1\ncph=$(openssl x509 -in \"$SOURCE_CERT\" -pubkey -noout 2>/dev/null | openssl pkey -pubin -outform DER 2>/dev/null | sha256sum | awk '{print $1}')\nkph=$(openssl pkey -in \"$SOURCE_KEY\" -pubout -outform DER 2>/dev/null | sha256sum | awk '{print $1}')\n[ -n \"$cph\" ] && [ \"$cph\" = \"$kph\" ] || exit 1\ninstall -m 0644 \"$SOURCE_CERT\" \"$D/site.crt.new\" && install -m 0600 \"$SOURCE_KEY\" \"$D/site.key.new\" || exit 1\nmv \"$D/site.crt.new\" \"$D/site.crt\"; mv \"$D/site.key.new\" \"$D/site.key\"\nnginx -t && systemctl reload nginx\nEOF_SYNC\n"
        "  chmod 0750 /usr/local/sbin/sync-v2node-nginx-cert\n"
        "  cat >/etc/systemd/system/v2node-nginx-cert-sync.service <<'EOF_SERVICE'\n[Unit]\nDescription=Sync renewed v2node certificate into Nginx\n[Service]\nType=oneshot\nExecStart=/usr/local/sbin/sync-v2node-nginx-cert\nEOF_SERVICE\n"
        "  cat >/etc/systemd/system/v2node-nginx-cert-sync.timer <<'EOF_TIMER'\n[Unit]\nDescription=Watch v2node certificate for Nginx\n[Timer]\nOnBootSec=5min\nOnUnitActiveSec=5min\nPersistent=true\n[Install]\nWantedBy=timers.target\nEOF_TIMER\n"
        "  cat >/var/www/v2node-cover/assets/site.css <<'EOF_CSS'\nbody{font-family:system-ui,sans-serif;max-width:760px;margin:12vh auto;padding:0 24px;color:#1f2937}nav a{margin-right:18px;color:#2563eb;text-decoration:none}.card{margin-top:36px;padding:28px;border:1px solid #e5e7eb;border-radius:16px}small{color:#6b7280}\nEOF_CSS\n"
        "  cat >/var/www/v2node-cover/index.html <<'EOF_HOME'\n<!doctype html><html><head><meta charset=utf-8><title>Service Portal</title><link rel=stylesheet href=/assets/site.css></head><body><nav><a href=/>Home</a><a href=/about/>About</a><a href=/help/>Help</a></nav><div class=card><h1>Service Portal</h1><p>Systems are operating normally.</p><small>Secure edge services</small></div></body></html>\nEOF_HOME\n"
        "  sed 's/Service Portal/About this service/;s/Systems are operating normally./This endpoint provides secure application delivery./' /var/www/v2node-cover/index.html >/var/www/v2node-cover/about/index.html\n"
        "  sed 's/Service Portal/Help Center/;s/Systems are operating normally./Contact your administrator if you cannot reach an application./' /var/www/v2node-cover/index.html >/var/www/v2node-cover/help/index.html\n"
        "  printf '%s\\n' '{\"status\":\"ok\"}' >/var/www/v2node-cover/api/status/index.html\n"
        "  conf=/etc/nginx/sites-available/v2node-cover\n"
        "  : >\"$conf\"\n"
        "  while read -r family address; do\n"
        "    [ -n \"$address\" ] || continue\n"
        "    if [ \"$family\" = inet6 ]; then printf 'listen [%s]:443 ssl;\\n' \"$address\" >>\"$conf\"; else printf 'listen %s:443 ssl;\\n' \"$address\" >>\"$conf\"; fi\n"
        "  done <<EOF_ADDRS\n$addresses\nEOF_ADDRS\n"
        "  cat >>\"$conf\" <<EOF_NGINX\nserver_name $V2NODE_FQDN;\nssl_certificate /etc/nginx/v2node-certs/site.crt;\nssl_certificate_key /etc/nginx/v2node-certs/site.key;\nssl_protocols TLSv1.2 TLSv1.3;\nroot /var/www/v2node-cover;\nlocation ^~ $V2NODE_XHTTP_PATH {\n proxy_pass https://127.0.0.1:443;\n proxy_ssl_verify off;\n proxy_ssl_server_name on;\n proxy_ssl_name \\$host;\n proxy_http_version 1.1;\n proxy_request_buffering off;\n proxy_buffering off;\n proxy_read_timeout 300s;\n proxy_send_timeout 300s;\n client_max_body_size 0;\n proxy_set_header Host \\$host;\n proxy_set_header X-V2Node-Proxy 1;\n proxy_set_header X-Forwarded-For \\$remote_addr;\n proxy_set_header X-Real-IP \\$remote_addr;\n proxy_set_header X-Forwarded-Proto https;\n}\nlocation = /api/status { default_type application/json; try_files /api/status/index.html =404; }\nlocation / { try_files \\$uri \\$uri/ =404; }\n}\nEOF_NGINX\n"
        "  rm -f /etc/nginx/sites-enabled/default\n"
        "  ln -sfn \"$conf\" /etc/nginx/sites-enabled/v2node-cover\n"
        "  if ! nginx -t; then nginx_cover_log 'generated Nginx configuration failed validation; v2node left running'; return 1; fi\n"
        "  if nginx -T 2>&1 | grep -E '^[[:space:]]*listen[[:space:]]+' | grep -E '(^|[[:space:]])(443|0\\.0\\.0\\.0:443|\\*:443|\\[::\\]:443)([[:space:];]|$)' >/dev/null; then nginx_cover_log 'refusing wildcard 443 after configuration'; return 1; fi\n"
        "  systemctl enable nginx >/dev/null 2>&1; systemctl restart nginx || return 1\n"
        "  systemctl daemon-reload; systemctl enable --now v2node-nginx-cert-sync.timer >/dev/null 2>&1 || nginx_cover_log 'certificate sync timer could not be enabled'\n"
        "  bind_ip=$(printf '%s\\n' \"$addresses\" | awk '$1==\"inet\"{print $2;exit}')\n"
        "  [ -n \"$bind_ip\" ] || bind_ip=$(printf '%s\\n' \"$addresses\" | awk '{print $2;exit}')\n"
        "  home_code=$(curl -ksS --resolve \"$V2NODE_FQDN:443:$bind_ip\" -o /dev/null -w '%{http_code}' \"https://$V2NODE_FQDN/\")\n"
        "  miss_code=$(curl -ksS --resolve \"$V2NODE_FQDN:443:$bind_ip\" -o /dev/null -w '%{http_code}' \"https://$V2NODE_FQDN/__missing_$(date +%s)\")\n"
        "  xhttp_code=$(curl -ksS --resolve \"$V2NODE_FQDN:443:$bind_ip\" -X POST -o /dev/null -w '%{http_code}' \"https://$V2NODE_FQDN$V2NODE_XHTTP_PATH\" || true)\n"
        "  [ \"$home_code\" = 200 ] || { nginx_cover_log \"cover home check failed: HTTP $home_code\"; return 1; }\n"
        "  [ \"$miss_code\" = 404 ] || { nginx_cover_log \"cover 404 check failed: HTTP $miss_code\"; return 1; }\n"
        "  case \"$xhttp_code\" in 000|502|503|504|'') nginx_cover_log \"XHTTP proxy check failed: HTTP $xhttp_code\"; return 1;; esac\n"
        "  nginx_cover_log \"Nginx cover ready; home=200 missing=404 xhttp=$xhttp_code\"\n"
        "}\n"
        "if ! deploy_nginx_cover >>\"$V2NODE_DEPLOY_LOG\" 2>&1; then\n"
        "  systemctl stop nginx >>\"$V2NODE_DEPLOY_LOG\" 2>&1 || true\n"
        "  nginx_cover_log 'Nginx cover setup stopped; v2node was left intact for manual completion' >>\"$V2NODE_DEPLOY_LOG\"\n"
        "fi\n"
    )


def _direct_acme_dns_wait(config: V2NodeDeployConfig) -> str:
    """Wait until the node FQDN resolves to this instance before v2node runs ACME.

    Issuing a real certificate is what keeps a direct hysteria2/anytls node from
    serving a self-signed certificate, which any active probe can spot instantly.
    """
    return (
        "  echo \"[$(date -Is)] waiting for $V2NODE_FQDN to resolve to this instance\"\n"
        "  DEBIAN_FRONTEND=noninteractive apt-get update -qq || true\n"
        "  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq dnsutils >/dev/null || true\n"
        "  acme_ip=''\n"
        "  acme_resolved=''\n"
        "  attempt=0\n"
        "  while [ \"$attempt\" -lt 120 ]; do\n"
        "    acme_ip=$(curl -fsS --max-time 3 http://169.254.169.254/latest/meta-data/public-ipv4 2>/dev/null || true)\n"
        "    acme_resolved=$(dig +short A \"$V2NODE_FQDN\" 2>/dev/null | sed 's/\\.$//' | grep -Fx \"$acme_ip\" | head -n1)\n"
        "    if [ -n \"$acme_ip\" ] && [ \"$acme_resolved\" = \"$acme_ip\" ]; then break; fi\n"
        "    attempt=$((attempt + 1)); sleep 5\n"
        "  done\n"
        "  if [ -z \"$acme_resolved\" ]; then\n"
        "    echo \"[$(date -Is)] $V2NODE_FQDN did not resolve to this instance; v2node will keep running but the certificate may fail\"\n"
        "  else\n"
        "    echo \"[$(date -Is)] $V2NODE_FQDN now resolves to $acme_ip\"\n"
        "  fi\n"
    )


def _port_hopping_nat(config: V2NodeDeployConfig) -> str:
    """Install reboot-persistent UDP NAT so the whole hopping range reaches the listener.

    Hysteria2 port hopping only varies the client side; the server still binds one
    port, so without this every hop that misses the listener simply times out.
    """
    ranges = " ".join(f"{start}:{end}" for start, end in config.port_hopping)
    return (
        "\n# UDP port-hopping NAT for hysteria2/tuic\n"
        f"V2NODE_HOP_RANGES={shlex.quote(ranges)}\n"
        "install_port_hopping_nat() {\n"
        "  command -v iptables >/dev/null 2>&1 || DEBIAN_FRONTEND=noninteractive apt-get install -y -qq iptables >/dev/null || return 1\n"
        "  install -d -m 0755 /usr/local/sbin\n"
        "  cat >/usr/local/sbin/lightsail-port-hopping <<EOF_HOP\n"
        "#!/bin/bash\n"
        "set -u\n"
        f"RANGES={shlex.quote(ranges)}\n"
        "TARGET=$V2NODE_LISTEN_PORT\n"
        "for r in \\$RANGES; do\n"
        "  iptables -t nat -C PREROUTING -p udp --dport \"\\$r\" -j REDIRECT --to-ports \"\\$TARGET\" 2>/dev/null \\\\\n"
        "    || iptables -t nat -A PREROUTING -p udp --dport \"\\$r\" -j REDIRECT --to-ports \"\\$TARGET\"\n"
        "done\n"
        "EOF_HOP\n"
        "  chmod 0750 /usr/local/sbin/lightsail-port-hopping\n"
        "  cat >/etc/systemd/system/lightsail-port-hopping.service <<'EOF_HOPSVC'\n"
        "[Unit]\nDescription=Lightsail hysteria2 port hopping NAT\nAfter=network-online.target\nWants=network-online.target\n\n"
        "[Service]\nType=oneshot\nRemainAfterExit=yes\nExecStart=/usr/local/sbin/lightsail-port-hopping\n\n"
        "[Install]\nWantedBy=multi-user.target\nEOF_HOPSVC\n"
        "  systemctl daemon-reload\n"
        "  systemctl enable --now lightsail-port-hopping.service >/dev/null 2>&1 || return 1\n"
        "  echo \"[$(date -Is)] port-hopping NAT installed: UDP $V2NODE_HOP_RANGES -> $V2NODE_LISTEN_PORT\"\n"
        "}\n"
        "install_port_hopping_nat >>\"$V2NODE_DEPLOY_LOG\" 2>&1 || "
        "echo \"[$(date -Is)] port-hopping NAT setup failed; only the exact listener port will accept clients\" "
        ">>\"$V2NODE_DEPLOY_LOG\"\n"
    )


def _v2node_agent_user_data(config: V2NodeDeployConfig) -> str:
    if not config.api_host.strip() or int(config.node_id) < 1 or not config.api_key:
        raise LightsailError("v2node 自动部署参数不完整", code="InvalidUserData")
    api_host = shlex.quote(config.api_host.rstrip("/"))
    api_key = shlex.quote(config.api_key)
    listen_host = "127.0.0.1" if config.profile == "nginx-cover" else "0.0.0.0"
    cert_mode = config.cert_mode or ""
    if config.profile == "direct-generic":
        listen_port = int(config.listen_port)
        transport = config.transport
        if not 1 <= listen_port <= 65535 or transport not in {"tcp", "udp"}:
            raise LightsailError(
                "v2node 通用直连部署参数无效", code="InvalidUserData"
            )
        listener_variables = (
            f"V2NODE_LISTEN_PORT={listen_port}\n"
            f"V2NODE_TRANSPORT={transport}\n"
        )
        http_precheck_condition = '[ "$V2NODE_BOOT_CERT_MODE" = http ]'
        socket_check = "ss -H -lun" if transport == "udp" else "ss -H -ltn"
        health_check = (
            "  attempt=0\n"
            "  while [ \"$attempt\" -lt 60 ]; do\n"
            "    if systemctl is-active --quiet v2node 2>/dev/null "
            f"&& {socket_check} 2>/dev/null | awk '{{print $4}}' | grep -Fqx "
            "\"$V2NODE_LISTEN_HOST:$V2NODE_LISTEN_PORT\"; then\n"
            "      echo \"[$(date -Is)] v2node is listening on $V2NODE_LISTEN_HOST:$V2NODE_LISTEN_PORT ($V2NODE_TRANSPORT)\"\n"
            "      return 0\n"
            "    fi\n"
            "    attempt=$((attempt + 1))\n"
            "    sleep 2\n"
            "  done\n"
            "  echo \"[$(date -Is)] timed out waiting for v2node on $V2NODE_LISTEN_HOST:$V2NODE_LISTEN_PORT ($V2NODE_TRANSPORT)\"\n"
        )
        # The router already refuses http/dns without a domain; if one is absent
        # here, skip the wait rather than fail script generation outright.
        if cert_mode in {"http", "dns"} and config.fqdn:
            acme_variables = f"V2NODE_FQDN={shlex.quote(config.fqdn)}\n"
            acme_wait = _direct_acme_dns_wait(config)
        else:
            acme_variables = ""
            acme_wait = ""
        if config.port_hopping:
            if transport != "udp":
                raise LightsailError(
                    "端口跳跃只适用于 UDP 协议", code="InvalidUserData"
                )
            hopping_block = _port_hopping_nat(config)
        else:
            hopping_block = ""
    else:
        acme_variables = ""
        acme_wait = ""
        hopping_block = ""
        listener_variables = ""
        http_precheck_condition = (
            '[ "$V2NODE_DEPLOY_PROFILE" = nginx-cover ] '
            '&& [ "$V2NODE_BOOT_CERT_MODE" = http ]'
        )
        health_check = (
            "  attempt=0\n"
            "  while [ \"$attempt\" -lt 60 ]; do\n"
            "    if systemctl is-active --quiet v2node 2>/dev/null "
            "&& ss -H -ltn 2>/dev/null | awk '{print $4}' | grep -Fqx "
            "\"$V2NODE_LISTEN_HOST:443\"; then\n"
            "      echo \"[$(date -Is)] v2node is listening on $V2NODE_LISTEN_HOST:443\"\n"
            "      return 0\n"
            "    fi\n"
            "    attempt=$((attempt + 1))\n"
            "    sleep 2\n"
            "  done\n"
            "  echo \"[$(date -Is)] timed out waiting for v2node on $V2NODE_LISTEN_HOST:443\"\n"
        )
    return (
        "\n# unattended v2node agent deployment\n"
        f"V2NODE_API_HOST={api_host}\n"
        f"V2NODE_NODE_ID={int(config.node_id)}\n"
        f"V2NODE_API_KEY={api_key}\n"
        f"V2NODE_LISTEN_HOST={listen_host}\n"
        f"{listener_variables}"
        f"V2NODE_DEPLOY_PROFILE={shlex.quote(config.profile)}\n"
        f"V2NODE_BOOT_CERT_MODE={shlex.quote(cert_mode)}\n"
        f"{acme_variables}"
        "V2NODE_DEPLOY_LOG=/var/log/lightsail-v2node-deploy.log\n"
        "deploy_v2node_agent() {\n"
        f"  if {http_precheck_condition}; then\n"
        "    if awk '$4==\"0A\" && $2 ~ /:0050$/ {found=1} END {exit !found}' /proc/net/tcp /proc/net/tcp6 2>/dev/null; then\n"
        "      echo \"[$(date -Is)] HTTP-01 requires free port 80 before v2node installation\"\n"
        "      return 1\n"
        "    fi\n"
        "  fi\n"
        f"{acme_wait}"
        "  echo \"[$(date -Is)] downloading official v2node installer\"\n"
        "  install -d -m 0700 /var/lib/lightsail-v2node\n"
        "  cd /var/lib/lightsail-v2node || return 1\n"
        "  if ! wget -q --timeout=30 --tries=3 "
        "https://raw.githubusercontent.com/wyx2685/v2node/master/script/install.sh "
        "-O install.sh; then\n"
        "    echo \"[$(date -Is)] failed to download v2node installer\"\n"
        "    return 1\n"
        "  fi\n"
        "  chmod 0700 install.sh\n"
        "  if ! bash install.sh --api-host \"$V2NODE_API_HOST\" "
        "--node-id \"$V2NODE_NODE_ID\" --api-key \"$V2NODE_API_KEY\"; then\n"
        "    echo \"[$(date -Is)] v2node installer failed\"\n"
        "    return 1\n"
        "  fi\n"
        f"{health_check}"
        "  systemctl status v2node --no-pager 2>/dev/null || true\n"
        "  return 1\n"
        "}\n"
        "deploy_v2node_agent >>\"$V2NODE_DEPLOY_LOG\" 2>&1 || "
        "echo \"[$(date -Is)] unattended v2node deployment did not complete\" "
        ">>\"$V2NODE_DEPLOY_LOG\"\n"
        f"{hopping_block}"
        "unset V2NODE_API_KEY\n"
        + (_nginx_cover_user_data(config) if config.profile == "nginx-cover" else "")
    )


def _network_tuning_user_data(*, has_v2node_deploy: bool) -> str:
    log_path = (
        "/var/log/lightsail-v2node-deploy.log"
        if has_v2node_deploy
        else "/var/log/lightsail-tuning.log"
    )
    return (
        "\n# BBR and proxy-server OS tuning (persistent via sysctl.d)\n"
        "cat >/etc/sysctl.d/99-lightsail-proxy.conf <<'EOF'\n"
        "net.core.default_qdisc=fq\n"
        "net.ipv4.tcp_congestion_control=bbr\n"
        "net.core.rmem_max=16777216\n"
        "net.core.wmem_max=16777216\n"
        "net.ipv4.tcp_rmem=4096 87380 16777216\n"
        "net.ipv4.tcp_wmem=4096 65536 16777216\n"
        "net.core.somaxconn=32768\n"
        "net.ipv4.tcp_max_syn_backlog=8192\n"
        "net.ipv4.tcp_fastopen=3\n"
        "net.ipv4.tcp_slow_start_after_idle=0\n"
        "net.ipv4.ip_local_port_range=10000 65000\n"
        "fs.file-max=1048576\n"
        "EOF\n"
        "cat >/etc/security/limits.d/99-lightsail-proxy.conf <<'EOF'\n"
        "* soft nofile 1048576\n"
        "* hard nofile 1048576\n"
        "root soft nofile 1048576\n"
        "root hard nofile 1048576\n"
        "EOF\n"
        f"NETWORK_TUNING_LOG={log_path}\n"
        "sysctl --system >>\"$NETWORK_TUNING_LOG\" 2>&1 || "
        "echo \"[$(date -Is)] warning: sysctl tuning was not fully applied\" "
        ">>\"$NETWORK_TUNING_LOG\"\n"
        "if [ \"$(sysctl -n net.ipv4.tcp_congestion_control 2>/dev/null)\" != bbr ]; then\n"
        "  echo \"[$(date -Is)] warning: BBR is not active after network tuning\" "
        ">>\"$NETWORK_TUNING_LOG\"\n"
        "fi\n"
    )


def build_instance_user_data(
    password: str | None,
    startup_script: str | None,
    startup_script_mode: str = "once",
    platform: str | None = None,
    blueprint_id: str | None = None,
    v2node_deploy: V2NodeDeployConfig | None = None,
    enable_network_tuning: bool = False,
) -> str | None:
    """合并密码初始化和自定义脚本；自定义内容仅提交给 AWS，不在平台落库。"""
    script = (startup_script or "").strip()
    if not password and not script and v2node_deploy is None and not enable_network_tuning:
        return None
    windows = _is_windows_platform(platform, blueprint_id)
    if startup_script_mode not in {"once", "every_boot"}:
        raise LightsailError("未知的开机脚本模式", code="InvalidUserData")
    if windows and startup_script_mode == "every_boot" and script:
        raise LightsailError(
            "Windows 暂只支持首次启动脚本；每次开机模式仅支持 Linux",
            code="InvalidUserData",
        )
    if windows and v2node_deploy is not None:
        raise LightsailError("v2node 自动部署仅支持 Linux 实例", code="InvalidUserData")
    if windows and enable_network_tuning:
        raise LightsailError("网络优化仅支持 Linux 实例", code="InvalidUserData")

    password_data = (
        build_password_user_data(password, platform=platform, blueprint_id=blueprint_id)
        if password
        else ""
    )
    if windows:
        combined = password_data
        if script:
            combined += "\n# custom startup script\n" + script + "\n"
    else:
        base = password_data or "#!/bin/bash\nset +e\n"
        if not base.startswith("#!"):
            base = "#!/bin/bash\nset +e\n" + base
        if enable_network_tuning:
            base += _network_tuning_user_data(
                has_v2node_deploy=v2node_deploy is not None
            )
        if v2node_deploy is not None:
            base += _v2node_agent_user_data(v2node_deploy)
        if script.startswith("#!"):
            script = "\n".join(script.splitlines()[1:]).lstrip()
        if script and startup_script_mode == "once":
            combined = base + "\n# custom first-boot script\n" + script + "\n"
        elif script:
            encoded = base64.b64encode((script + "\n").encode("utf-8")).decode("ascii")
            combined = (
                base
                + "\n# install a systemd oneshot service that runs on every boot\n"
                + "install -d -m 0755 /usr/local/sbin\n"
                + f"printf '%s' '{encoded}' | base64 -d > /usr/local/sbin/lightsail-custom-boot.sh\n"
                + "chmod 0700 /usr/local/sbin/lightsail-custom-boot.sh\n"
                + "cat > /etc/systemd/system/lightsail-custom-boot.service <<'EOF'\n"
                + "[Unit]\nDescription=Lightsail custom boot script\nWants=network-online.target\nAfter=network-online.target\n\n"
                + "[Service]\nType=oneshot\nExecStart=/bin/bash /usr/local/sbin/lightsail-custom-boot.sh\nTimeoutStartSec=15min\n\n"
                + "[Install]\nWantedBy=multi-user.target\nEOF\n"
                + "systemctl daemon-reload\n"
                + "systemctl enable lightsail-custom-boot.service\n"
                + "systemctl start lightsail-custom-boot.service || true\n"
            )
        else:
            combined = base

    if len(combined.encode("utf-8")) > 16000:
        raise LightsailError("合并后的开机脚本超过 16KB，请精简脚本", code="InvalidUserData")
    return combined


def open_all_instance_ports(client, instance_name: str) -> None:
    """
    将实例公网防火墙设为：
    - 所有协议 / 0-65535 / 任意 IPv4 + IPv6
    - 保留 Lightsail 浏览器 SSH(22) 与浏览器 RDP(3389)
    """
    port_infos = [
        {
            "fromPort": 0,
            "toPort": 65535,
            "protocol": "all",
            "cidrs": ["0.0.0.0/0"],
            "ipv6Cidrs": ["::/0"],
        },
        {
            "fromPort": 22,
            "toPort": 22,
            "protocol": "tcp",
            "cidrListAliases": ["lightsail-connect"],
        },
        {
            "fromPort": 3389,
            "toPort": 3389,
            "protocol": "tcp",
            "cidrListAliases": ["lightsail-connect"],
        },
    ]
    try:
        client.put_instance_public_ports(portInfos=port_infos, instanceName=instance_name)
    except ClientError:
        # 部分账号/镜像对 lightsail-connect 条目敏感时，降级为仅全端口开放
        client.put_instance_public_ports(
            portInfos=[
                {
                    "fromPort": 0,
                    "toPort": 65535,
                    "protocol": "all",
                    "cidrs": ["0.0.0.0/0"],
                    "ipv6Cidrs": ["::/0"],
                }
            ],
            instanceName=instance_name,
        )


def create_instance(
    access_key_id: str,
    secret_access_key: str,
    region: str,
    instance_name: str,
    blueprint_id: str,
    bundle_id: str,
    availability_zone: str | None = None,
    allocate_static_ip: bool = True,
    password: str | None = None,
    platform: str | None = None,
    open_all_ports: bool = True,
    startup_script: str | None = None,
    startup_script_mode: str = "once",
    v2node_deploy: V2NodeDeployConfig | None = None,
    enable_network_tuning: bool = False,
) -> dict[str, Any]:
    try:
        client = make_client(access_key_id, secret_access_key, region)
        az = availability_zone
        if not az:
            regions = get_regions(access_key_id, secret_access_key)
            match = next((r for r in regions if r["name"] == region), None)
            azs = (match or {}).get("availability_zones") or []
            az = azs[0] if azs else f"{region}a"

        create_kwargs: dict[str, Any] = {
            "instanceNames": [instance_name],
            "availabilityZone": az,
            "blueprintId": blueprint_id,
            "bundleId": bundle_id,
        }
        user_data = build_instance_user_data(
            password,
            startup_script,
            startup_script_mode,
            platform=platform,
            blueprint_id=blueprint_id,
            v2node_deploy=v2node_deploy,
            enable_network_tuning=enable_network_tuning,
        )
        if user_data:
            create_kwargs["userData"] = user_data

        client.create_instances(**create_kwargs)

        # 等待实例离开 pending，再配置防火墙 / 静态 IP
        _wait_instance_not_pending(client, instance_name, timeout=120)

        firewall_opened = False
        firewall_error: str | None = None
        if open_all_ports:
            try:
                open_all_instance_ports(client, instance_name)
                firewall_opened = True
            except Exception as exc:  # noqa: BLE001
                # 实例已创建成功，防火墙失败不整体失败
                firewall_error = str(exc)
                logger.exception("开放全部端口失败: %s", instance_name)

        static_ip_name = None
        static_ip_error = False
        if allocate_static_ip:
            static_ip_name = f"{instance_name}-sip-{int(time.time())}"
            try:
                client.allocate_static_ip(staticIpName=static_ip_name)
                client.attach_static_ip(staticIpName=static_ip_name, instanceName=instance_name)
            except Exception:
                # 绑定失败时尽量释放，避免残留计费
                try:
                    client.release_static_ip(staticIpName=static_ip_name)
                except Exception:  # noqa: BLE001
                    logger.exception("释放孤立静态 IP 失败: %s", static_ip_name)
                static_ip_name = None
                static_ip_error = True

        parts = ["实例创建请求已提交"]
        if firewall_opened:
            parts.append("已开放全部防火墙端口(0-65535)")
        elif open_all_ports and firewall_error:
            parts.append("开放全部端口失败，可稍后在控制台手动放行")
        if static_ip_name:
            parts.append("并已分配静态 IP")
        elif allocate_static_ip and static_ip_error:
            parts.append("自动绑定静态 IP 失败，可稍后使用「换 IP」功能")
        if password:
            parts.append("已注入自定义密码（首次启动后生效）")
        if startup_script:
            label = "每次开机" if startup_script_mode == "every_boot" else "首次启动"
            parts.append(f"已注入{label}脚本")
        if v2node_deploy is not None:
            parts.append("已注入 v2node 无人值守部署脚本")

        return {
            "name": instance_name,
            "region": region,
            "static_ip_name": static_ip_name,
            "message": "，".join(parts) if len(parts) == 1 else parts[0] + "，" + "，".join(parts[1:]),
        }
    except LightsailError:
        raise
    except Exception as exc:  # noqa: BLE001
        _raise_from_aws(exc)
        return {}


def _wait_instance_not_pending(client, name: str, timeout: int = 120) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            inst = client.get_instance(instanceName=name).get("instance") or {}
            state = (inst.get("state") or {}).get("name") or ""
            if state and state.lower() not in {"pending", ""}:
                return
        except ClientError:
            pass
        time.sleep(3)


def start_instance(access_key_id: str, secret_access_key: str, region: str, name: str) -> None:
    try:
        client = make_client(access_key_id, secret_access_key, region)
        client.start_instance(instanceName=name)
    except Exception as exc:  # noqa: BLE001
        _raise_from_aws(exc)


def stop_instance(access_key_id: str, secret_access_key: str, region: str, name: str) -> None:
    try:
        client = make_client(access_key_id, secret_access_key, region)
        client.stop_instance(instanceName=name)
    except Exception as exc:  # noqa: BLE001
        _raise_from_aws(exc)


def reboot_instance(access_key_id: str, secret_access_key: str, region: str, name: str) -> None:
    try:
        client = make_client(access_key_id, secret_access_key, region)
        client.reboot_instance(instanceName=name)
    except Exception as exc:  # noqa: BLE001
        _raise_from_aws(exc)


def change_static_ip(
    access_key_id: str,
    secret_access_key: str,
    region: str,
    name: str,
    release_old: bool = True,
) -> dict[str, Any]:
    """分配新静态 IP → detach 旧 → attach 新 → release 旧。"""
    client = make_client(access_key_id, secret_access_key, region)
    new_sip_name: str | None = None
    old_sip_name: str | None = None
    old_detached = False
    new_attached = False
    try:
        inst = client.get_instance(instanceName=name).get("instance") or {}
        state = ((inst.get("state") or {}).get("name") or "").lower()
        if state == "pending":
            raise LightsailError("实例处于 pending 状态，请稍后再试换 IP", code="Pending")

        old_ip = inst.get("publicIpAddress")
        static_ips = _paginate_static_ips(client)
        old_sip = next(
            (s for s in static_ips if s.get("isAttached") and s.get("attachedTo") == name),
            None,
        )
        old_sip_name = old_sip.get("name") if old_sip else None

        new_sip_name = f"{name}-sip-{int(time.time())}"
        client.allocate_static_ip(staticIpName=new_sip_name)

        if old_sip_name:
            client.detach_static_ip(staticIpName=old_sip_name)
            old_detached = True

        client.attach_static_ip(staticIpName=new_sip_name, instanceName=name)
        new_attached = True

        if old_sip_name and release_old:
            try:
                client.release_static_ip(staticIpName=old_sip_name)
            except Exception:  # noqa: BLE001
                logger.exception("释放旧静态 IP 失败: %s", old_sip_name)

        # 稍等再读新 IP
        time.sleep(2)
        try:
            refreshed = client.get_instance(instanceName=name).get("instance") or {}
            new_ip = refreshed.get("publicIpAddress")
        except Exception:  # noqa: BLE001
            new_ip = None

        return {
            "instance_name": name,
            "region": region,
            "old_ip": old_ip,
            "new_ip": new_ip,
            "old_static_ip_name": old_sip_name,
            "static_ip_name": new_sip_name,
            "message": "已更换静态 IP",
        }
    except LightsailError:
        _rollback_ip_change(
            client, name, old_sip_name, new_sip_name, old_detached, new_attached
        )
        raise
    except Exception as exc:  # noqa: BLE001
        _rollback_ip_change(
            client, name, old_sip_name, new_sip_name, old_detached, new_attached
        )
        _raise_from_aws(exc)
        return {}


def release_static_ip(
    access_key_id: str,
    secret_access_key: str,
    region: str,
    static_ip_name: str,
) -> None:
    try:
        make_client(access_key_id, secret_access_key, region).release_static_ip(
            staticIpName=static_ip_name
        )
    except Exception as exc:  # noqa: BLE001
        _raise_from_aws(exc)


def restore_static_ip_change(
    access_key_id: str,
    secret_access_key: str,
    region: str,
    instance_name: str,
    old_static_ip_name: str,
    new_static_ip_name: str,
) -> None:
    """Restore the retained old static IP and release the newly allocated address."""
    client = make_client(access_key_id, secret_access_key, region)
    _rollback_ip_change(
        client,
        instance_name,
        old_static_ip_name,
        new_static_ip_name,
        old_detached=True,
        new_attached=True,
    )


def _rollback_ip_change(
    client,
    instance_name: str,
    old_sip_name: str | None,
    new_sip_name: str | None,
    old_detached: bool,
    new_attached: bool,
) -> None:
    """Best-effort rollback that restores the old address before releasing the new one."""
    if new_sip_name and new_attached:
        try:
            client.detach_static_ip(staticIpName=new_sip_name)
        except Exception:  # noqa: BLE001
            logger.exception("回滚解绑新静态 IP 失败: %s", new_sip_name)
    if old_sip_name and old_detached:
        try:
            client.attach_static_ip(staticIpName=old_sip_name, instanceName=instance_name)
        except Exception:  # noqa: BLE001
            logger.exception("回滚恢复旧静态 IP 失败: %s", old_sip_name)
    if new_sip_name:
        try:
            client.release_static_ip(staticIpName=new_sip_name)
        except Exception:  # noqa: BLE001
            logger.exception("回滚释放新静态 IP 失败: %s", new_sip_name)


def _release_static_ip_after_delete(client, sip_name: str, timeout: int = 30) -> bool:
    """Wait for asynchronous instance deletion to detach an address, then release it."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            client.release_static_ip(staticIpName=sip_name)
            return True
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code == "NotFoundException":
                return True
            if code != "InvalidInputException":
                logger.warning("释放静态 IP %s 失败: %s", sip_name, exc)
                return False
            time.sleep(2)
    logger.warning("实例删除后静态 IP %s 仍未解绑，未能自动释放", sip_name)
    return False


def delete_instance_and_static_ips(
    access_key_id: str, secret_access_key: str, region: str, name: str
) -> dict[str, Any]:
    """先记录关联静态 IP，删实例，再 release 静态 IP。"""
    try:
        client = make_client(access_key_id, secret_access_key, region)
        static_ips = _paginate_static_ips(client)
        related = [
            s.get("name")
            for s in static_ips
            if s.get("name")
            and (
                (s.get("isAttached") and s.get("attachedTo") == name)
                or (s.get("name") or "").startswith(f"{name}-sip-")
                or (s.get("name") or "").startswith(f"{name}-ip")
            )
        ]
        # 去重
        related = list(dict.fromkeys([n for n in related if n]))

        client.delete_instance(instanceName=name, forceDeleteAddOns=True)

        released: list[str] = []
        unreleased: list[str] = []
        for sip_name in related:
            if _release_static_ip_after_delete(client, sip_name):
                released.append(sip_name)
            else:
                unreleased.append(sip_name)

        message = f"实例已删除，释放静态 IP: {', '.join(released) if released else '无'}"
        if unreleased:
            message += f"；以下 IP 需到 AWS 控制台确认: {', '.join(unreleased)}"
        return {
            "name": name,
            "region": region,
            "released_static_ips": released,
            "message": message,
        }
    except Exception as exc:  # noqa: BLE001
        _raise_from_aws(exc)
        return {}


def get_metric_sum_bytes(
    access_key_id: str,
    secret_access_key: str,
    region: str,
    name: str,
    metric_name: str,
    start: datetime,
    end: datetime,
    period: int = 86400,
) -> int:
    try:
        client = make_client(access_key_id, secret_access_key, region)
        resp = client.get_instance_metric_data(
            instanceName=name,
            metricName=metric_name,
            period=period,
            startTime=start,
            endTime=end,
            unit="Bytes",
            statistics=["Sum"],
        )
        total = 0.0
        for dp in resp.get("metricData", []) or []:
            if dp.get("sum") is not None:
                total += float(dp["sum"])
        return int(total)
    except Exception as exc:  # noqa: BLE001
        _raise_from_aws(exc)
        return 0


def get_metric_series(
    access_key_id: str,
    secret_access_key: str,
    region: str,
    name: str,
    start: datetime,
    end: datetime,
    period: int,
) -> list[dict[str, Any]]:
    try:
        client = make_client(access_key_id, secret_access_key, region)

        def fetch(metric: str) -> dict[datetime, float]:
            resp = client.get_instance_metric_data(
                instanceName=name,
                metricName=metric,
                period=period,
                startTime=start,
                endTime=end,
                unit="Bytes",
                statistics=["Sum"],
            )
            out: dict[datetime, float] = {}
            for dp in resp.get("metricData", []) or []:
                ts = dp.get("timestamp")
                if ts is None:
                    continue
                if isinstance(ts, datetime) and ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
                out[ts] = float(dp.get("sum") or 0)
            return out

        inn = fetch("NetworkIn")
        outt = fetch("NetworkOut")
        keys = sorted(set(inn) | set(outt))
        return [
            {
                "timestamp": k,
                "network_in_bytes": inn.get(k, 0.0),
                "network_out_bytes": outt.get(k, 0.0),
            }
            for k in keys
        ]
    except Exception as exc:  # noqa: BLE001
        _raise_from_aws(exc)
        return []
