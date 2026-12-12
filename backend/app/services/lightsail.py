"""Lightsail boto3 封装。所有调用使用调用方传入的用户密钥，不用环境默认凭证。"""

from __future__ import annotations

import base64
import logging
import re
import time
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
                    "monthly_transfer_gb": ((inst.get("networking") or {}).get("monthlyTransfer") or {}).get("gbPerMonthAllocated"),
                    "public_ip": inst.get("publicIpAddress"),
                    "_ip_observed_at": datetime.now(timezone.utc),
                    "private_ip": inst.get("privateIpAddress"),
                    "blueprint_id": inst.get("blueprintId"),
                    "blueprint_name": inst.get("blueprintName"),
                    "bundle_id": inst.get("bundleId"),
                    "is_static_ip": bool(inst.get("isStaticIp") or sip),
                    "static_ip_name": sip.get("name") if sip else None,
                    "created_at": created,
                    "cpu_count": (inst.get("hardware") or {}).get("cpuCount"),
                    "ram_size_gb": (inst.get("hardware") or {}).get("ramSizeInGb"),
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
            "monthly_transfer_gb": ((inst.get("networking") or {}).get("monthlyTransfer") or {}).get("gbPerMonthAllocated"),
            "public_ip": inst.get("publicIpAddress"),
            "_ip_observed_at": datetime.now(timezone.utc),
            "private_ip": inst.get("privateIpAddress"),
            "blueprint_id": inst.get("blueprintId"),
            "blueprint_name": inst.get("blueprintName"),
            "bundle_id": inst.get("bundleId"),
            "is_static_ip": bool(inst.get("isStaticIp") or sip),
            "static_ip_name": sip.get("name") if sip else None,
            "created_at": created,
            "cpu_count": (inst.get("hardware") or {}).get("cpuCount"),
            "ram_size_gb": (inst.get("hardware") or {}).get("ramSizeInGb"),
            "disks": [{"name": d.get("name"), "size_gb": d.get("sizeInGb"), "is_system": bool(d.get("isSystemDisk"))} for d in (inst.get("hardware") or {}).get("disks", [])],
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



def build_instance_user_data(
    password: str | None,
    startup_script: str | None,
    startup_script_mode: str = "once",
    platform: str | None = None,
    blueprint_id: str | None = None,
) -> str | None:
    """合并密码初始化和自定义开机脚本；自定义内容仅提交给 AWS，不在平台落库。"""
    script = (startup_script or "").strip()
    if not password and not script:
        return None
    windows = _is_windows_platform(platform, blueprint_id)
    if startup_script_mode not in {"once", "every_boot"}:
        raise LightsailError("未知的开机脚本模式", code="InvalidUserData")
    if windows and startup_script_mode == "every_boot" and script:
        raise LightsailError(
            "Windows 暂只支持首次启动脚本；每次开机模式仅支持 Linux",
            code="InvalidUserData",
        )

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


def assert_instance_missing(access_key: str, secret_key: str, region: str, name: str) -> None:
    """Only an explicit AWS NotFound permits retrying creation."""
    try:
        response = make_client(access_key, secret_key, region).get_instance(instanceName=name)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in {"NotFoundException", "NotFound"}:
            return
        raise LightsailError(
            "无法向 AWS 核对同名实例状态，已停止重试，请稍后刷新实例列表。",
            code="CreateStatusUnknown",
        ) from exc
    except Exception as exc:
        raise LightsailError(
            "AWS 状态核对失败，已停止重试，请稍后刷新实例列表。",
            code="CreateStatusUnknown",
        ) from exc
    if (response.get("instance") or {}).get("name") == name:
        raise LightsailError(
            f"已在 AWS 发现同名实例 {name}，未重复创建。请查看实例并检查端口、静态 IP 和登录配置。",
            code="InstanceAlreadyExists",
        )
    raise LightsailError("AWS 未返回可确认的实例状态，已停止重试。", code="CreateStatusUnknown")


def _create_instances_with_network_retry(client, create_kwargs: dict[str, Any]) -> int:
    """Retry AWS network-initialization rejection only after checking the same name."""
    name = create_kwargs["instanceNames"][0]
    for attempt in range(3):
        try:
            client.create_instances(**create_kwargs)
            return attempt
        except ClientError as exc:
            error = exc.response.get("Error", {})
            retryable = (
                error.get("Code") == "InvalidInputException"
                and "trouble with your network settings" in error.get("Message", "").lower()
            )
            if not retryable:
                raise
            if attempt < 2:
                time.sleep(5 * (attempt + 1))
            try:
                response = client.get_instance(instanceName=name)
            except ClientError as lookup_error:
                if lookup_error.response.get("Error", {}).get("Code") not in {"NotFoundException", "NotFound"}:
                    raise LightsailError(
                        "AWS 返回网络配置错误，随后无法核对实例状态，已停止重试。请先刷新实例列表检查。",
                        code="CreateStatusUnknown",
                    ) from lookup_error
            except Exception as lookup_error:
                raise LightsailError(
                    "AWS 返回网络配置错误，实例状态核对失败，已停止重试。请先刷新实例列表检查。",
                    code="CreateStatusUnknown",
                ) from lookup_error
            else:
                if (response.get("instance") or {}).get("name") == name:
                    raise LightsailError(
                        f"AWS 返回网络配置错误，但已发现同名实例 {name}，已停止重试。请先到实例列表核对，再补齐端口和密码。",
                        code="CreateNeedsReconciliation",
                    ) from exc
                raise LightsailError(
                    "AWS 返回网络配置错误，实例状态尚未确认，已停止重试。请先刷新实例列表检查。",
                    code="CreateStatusUnknown",
                ) from exc
            if attempt == 2:
                raise LightsailError(
                    "AWS 网络配置错误，已使用原名称重试 2 次仍失败，目前尚未查询到该实例。请稍后刷新列表核对后再补开。",
                    code="CreateNetworkInitializationFailed",
                ) from exc
            logger.warning("AWS 网络配置初始化失败，核对未发现实例 %s，准备第 %s 次重试", name, attempt + 1)
    raise LightsailError("实例创建状态未确认")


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
        )
        if user_data:
            create_kwargs["userData"] = user_data

        create_retries = _create_instances_with_network_retry(client, create_kwargs)

        # 必须等到 running 再改防火墙：pending/unknown 期间 AWS 会拒绝
        _wait_instance_running(client, instance_name)

        firewall_opened = False
        firewall_error: str | None = None
        if open_all_ports:
            firewall_error = _open_ports_with_retry(client, instance_name)
            firewall_opened = firewall_error is None
            if firewall_error:
                logger.error("开放全部端口失败: %s: %s", instance_name, firewall_error)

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
        if create_retries:
            parts.append(f"AWS 网络配置异常已按原名称重试 {create_retries} 次后恢复")
        if firewall_opened:
            parts.append("已开放全部防火墙端口(0-65535)")
        elif open_all_ports and firewall_error:
            parts.append(f"防火墙放行失败（{firewall_error}），端口未开放，请在控制台放行")
        if static_ip_name:
            parts.append("并已分配静态 IP")
        elif allocate_static_ip and static_ip_error:
            parts.append("自动绑定静态 IP 失败，可稍后使用「换 IP」功能")
        if password:
            parts.append("已注入自定义密码（首次启动后生效）")
        if startup_script:
            label = "每次开机" if startup_script_mode == "every_boot" else "首次启动"
            parts.append(f"已注入{label}脚本")

        return {
            "name": instance_name,
            "region": region,
            "static_ip_name": static_ip_name,
            "firewall_ok": not (open_all_ports and firewall_error),
            "firewall_error": firewall_error,
            "message": "，".join(parts) if len(parts) == 1 else parts[0] + "，" + "，".join(parts[1:]),
        }
    except LightsailError:
        raise
    except Exception as exc:  # noqa: BLE001
        _raise_from_aws(exc)
        return {}


def _wait_instance_running(client, name: str, timeout: int = 240) -> bool:
    """Wait until AWS reports ``running``; return False on timeout instead of raising.

    Lightsail reports transient states such as ``pending`` and ``unknown`` right after
    creation, and rejects firewall changes while the instance is in them.
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            inst = client.get_instance(instanceName=name).get("instance") or {}
            state = (inst.get("state") or {}).get("name") or ""
            if state.lower() == "running":
                return True
        except ClientError:
            pass
        time.sleep(3)
    return False


FIREWALL_RETRY_ATTEMPTS = 8
FIREWALL_RETRY_DELAY_SECONDS = 15


def port_states_cover(port_states: Any, port: int, protocol: str = "tcp") -> bool:
    """True when an open rule covers ``port``.

    A protocol-"all" rule is read back by Lightsail as ``-1`` (verified against real
    instances), so ``tcp``, ``all`` and ``-1`` all count.
    """
    for item in port_states or []:
        if str(item.get("state") or "").lower() != "open":
            continue
        if str(item.get("protocol") or "").lower() not in {protocol, "all", "-1"}:
            continue
        try:
            low, high = int(item.get("fromPort")), int(item.get("toPort"))
        except (TypeError, ValueError):
            continue
        if low <= int(port) <= high:
            return True
    return False


def instance_port_open(
    access_key_id: str,
    secret_access_key: str,
    region: str,
    name: str,
    port: int,
    protocol: str = "tcp",
) -> bool:
    try:
        client = make_client(access_key_id, secret_access_key, region)
        states = client.get_instance_port_states(instanceName=name).get("portStates")
        return port_states_cover(states, port, protocol)
    except Exception as exc:  # noqa: BLE001
        _raise_from_aws(exc)
        return False


def _open_ports_with_retry(
    client, instance_name: str, verify_port: int = 443
) -> str | None:
    """Open the firewall, retrying transient AWS errors, then read it back.

    Returns None on success or a message describing the last failure.
    """
    last_error = "未知错误"
    for attempt in range(FIREWALL_RETRY_ATTEMPTS):
        if attempt:
            time.sleep(FIREWALL_RETRY_DELAY_SECONDS)
        try:
            open_all_instance_ports(client, instance_name)
            states = client.get_instance_port_states(
                instanceName=instance_name
            ).get("portStates")
            if port_states_cover(states, verify_port):
                return None
            last_error = f"放行后读回的防火墙规则不包含 TCP {verify_port}"
        except Exception as exc:  # noqa: BLE001
            last_error = str(exc)
        logger.warning(
            "开放防火墙第 %s/%s 次未成功 %s: %s",
            attempt + 1,
            FIREWALL_RETRY_ATTEMPTS,
            instance_name,
            last_error,
        )
    return last_error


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
    client=None,
) -> int:
    try:
        if client is None:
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
    client=None,
) -> list[dict[str, Any]]:
    try:
        if client is None:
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
