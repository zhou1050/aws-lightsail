from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: "UserOut"


class LoginRequest(BaseModel):
    username: str
    password: str


class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str = Field(min_length=6)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    is_admin: bool
    monthly_limit_gb: float | None = None
    auto_stop_on_limit_default: bool = False
    created_at: datetime
    has_credentials: bool = False
    credential_count: int = 0


class UserCreate(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    password: str = Field(min_length=6)
    is_admin: bool = False
    monthly_limit_gb: float | None = None
    auto_stop_on_limit_default: bool = False


class UserUpdate(BaseModel):
    password: str | None = Field(default=None, min_length=6)
    is_admin: bool | None = None
    monthly_limit_gb: float | None = None
    auto_stop_on_limit_default: bool | None = None


class CredentialCreate(BaseModel):
    access_key_id: str = Field(min_length=16, max_length=128)
    secret_access_key: str = Field(min_length=16, max_length=128)
    account_label: str | None = None
    is_default: bool = False


class CredentialUpdate(BaseModel):
    access_key_id: str | None = Field(default=None, min_length=16, max_length=128)
    secret_access_key: str | None = Field(default=None, min_length=16, max_length=128)
    account_label: str | None = None
    is_default: bool | None = None


class CredentialItem(BaseModel):
    id: int
    access_key_masked: str
    account_label: str | None = None
    is_default: bool = False
    last_validated_at: datetime | None = None
    created_at: datetime | None = None
    # Lightsail 配额（vCPU/Region，如 5V/8V/32V）
    vcpu_quota: float | None = None
    vcpu_tier: str | None = None
    static_ip_quota: float | None = None
    used_vcpu: float | None = None
    used_instance_count: int | None = None
    remaining_vcpu: float | None = None
    quota_region: str | None = None
    quota_message: str | None = None
    quota_checked_at: datetime | None = None


class CredentialListOut(BaseModel):
    items: list[CredentialItem]
    has_credentials: bool


# 兼容旧前端字段（单对象），同时提供列表
class CredentialOut(BaseModel):
    has_credentials: bool
    items: list[CredentialItem] = []
    # 默认凭证摘要
    id: int | None = None
    access_key_masked: str | None = None
    account_label: str | None = None
    last_validated_at: datetime | None = None


class InstanceCreate(BaseModel):
    region: str
    instance_name: str = Field(min_length=2, max_length=64, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9\-]*$")
    blueprint_id: str
    bundle_id: str
    allocate_static_ip: bool = True
    availability_zone: str | None = None
    credential_id: int | None = None
    # 自定义登录密码（通过 userData 注入；不落库）
    password: str | None = Field(default=None, min_length=8, max_length=64)
    # 可选：LINUX_UNIX / WINDOWS，用于选择注入脚本
    platform: str | None = None
    # 创建后开放全部防火墙端口（0-65535 / all / 任意 IPv4+IPv6）
    open_all_ports: bool = True
    # AWS Lightsail userData；只在创建请求中使用，不写入数据库
    startup_script: str | None = Field(default=None, max_length=14000)
    startup_script_mode: str = Field(default="once", pattern="^(once|every_boot)$")
    enable_network_tuning: bool = False
    # 可选：创建完成后同时绑定一个现有面板节点
    xiaov2board_node_id: int | None = Field(default=None, ge=1)
    xiaov2board_node_type: str | None = Field(
        default=None,
        pattern="^(shadowsocks|vmess|vless|trojan|tuic|hysteria|anytls|v2node)$",
    )
    # 可选：从一个 tags 含 template、show=0 的 v2node 创建新节点并绑定。
    xiaov2board_template_id: int | None = Field(default=None, ge=1)
    xiaov2board_sni_id: int | None = Field(default=None, ge=1)
    # 可选：覆盖模板里保存的 group_id，不传则沿用模板原值（向后兼容）。
    group_id: list[int] | None = None
    auto_deploy_v2node: bool = False
    takeover_bound_node: bool = False
    # Nginx 掩护档专用；服务端还会校验它属于 dnsmgr 已管理域名。
    target_hostname: str | None = Field(default=None, min_length=3, max_length=253)
    confirm_dns_overwrite: bool = False
    monitor_enabled: bool = False
    monitor_port: int = Field(default=443, ge=1, le=65535)
    monitor_failure_threshold: int = Field(default=3, ge=2, le=10)
    monitor_cooldown_minutes: int = Field(default=360, ge=30, le=10080)
    auto_change_ip: bool = False


class InstanceReplaceRequest(BaseModel):
    new_instance_name: str = Field(
        min_length=2,
        max_length=64,
        pattern=r"^[a-zA-Z0-9][a-zA-Z0-9\-]*$",
    )
    bundle_id: str | None = Field(default=None, max_length=128)
    target_region: str | None = Field(default=None, max_length=32)
    enable_network_tuning: bool = True

    @field_validator("bundle_id", "target_region")
    @classmethod
    def strip_optional_replace_fields(cls, value: str | None) -> str | None:
        normalized = value.strip() if value is not None else ""
        return normalized or None


class InstanceSettingsUpdate(BaseModel):
    monthly_limit_gb: float | None = None
    auto_stop_on_limit: bool | None = None
    note: str | None = None
    monitor_enabled: bool | None = None
    monitor_port: int | None = Field(default=None, ge=1, le=65535)
    monitor_failure_threshold: int | None = Field(default=None, ge=2, le=10)
    monitor_cooldown_minutes: int | None = Field(default=None, ge=30, le=10080)
    entry_failover_cooldown_minutes: int | None = Field(default=None, ge=1, le=1440)
    entry_failover_max_changes_per_day: int | None = Field(default=None, ge=1, le=144)
    auto_change_ip: bool | None = None
    xiaov2board_node_id: int | None = Field(default=None, ge=1)
    xiaov2board_node_type: str | None = Field(
        default=None,
        pattern="^(shadowsocks|vmess|vless|trojan|tuic|hysteria|anytls|v2node)$",
    )


class ExternalNodeCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    region: str = Field(min_length=1, max_length=32)
    external_host: str = Field(min_length=1, max_length=255)
    note: str | None = Field(default=None, max_length=255)
    monitor_enabled: bool = False
    monitor_port: int = Field(default=443, ge=1, le=65535)
    monitor_failure_threshold: int = Field(default=3, ge=2, le=10)
    xiaov2board_node_id: int | None = Field(default=None, ge=1)
    xiaov2board_node_type: Literal["v2node"] | None = None
    active_entry_id: int | None = Field(default=None, ge=1)
    takeover_bound_node: bool = False
    auto_change_ip: bool = False

    @field_validator("name", "region", "external_host")
    @classmethod
    def strip_required_external_fields(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("不能为空")
        return normalized


class ExternalNodeUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    region: str | None = Field(default=None, min_length=1, max_length=32)
    external_host: str | None = Field(default=None, min_length=1, max_length=255)
    note: str | None = Field(default=None, max_length=255)
    monitor_enabled: bool | None = None
    monitor_port: int | None = Field(default=None, ge=1, le=65535)
    monitor_failure_threshold: int | None = Field(default=None, ge=2, le=10)
    xiaov2board_node_id: int | None = Field(default=None, ge=1)
    xiaov2board_node_type: Literal["v2node"] | None = None
    active_entry_id: int | None = Field(default=None, ge=1)
    takeover_bound_node: bool = False
    auto_change_ip: bool | None = None

    @field_validator("name", "region", "external_host")
    @classmethod
    def strip_optional_external_fields(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("不能为空")
        return normalized


class ExternalNodeOut(BaseModel):
    id: int
    name: str
    region: str
    external_host: str
    note: str | None = None
    monitor_enabled: bool
    monitor_port: int
    monitor_failure_threshold: int
    monitor_status: str
    monitor_failures: int
    monitor_last_checked_at: datetime | None = None
    monitor_message: str | None = None
    xiaov2board_node_id: int | None = None
    xiaov2board_node_type: str | None = None
    active_entry_id: int | None = None
    auto_change_ip: bool = False
    traffic_applicable: bool = False
    created_at: datetime


class InstanceTraffic(BaseModel):
    in_gb: float = 0
    out_gb: float = 0
    total_gb: float = 0
    limit_gb: float | None = None
    over_limit: bool = False
    year_month: str | None = None
    last_synced_at: datetime | None = None
    source: str = "AWS Lightsail Metrics"


class InstanceOut(BaseModel):
    name: str
    region: str
    availability_zone: str | None = None
    state: str
    public_ip: str | None = None
    private_ip: str | None = None
    blueprint_id: str | None = None
    blueprint_name: str | None = None
    bundle_id: str | None = None
    is_static_ip: bool = False
    static_ip_name: str | None = None
    created_at: datetime | None = None
    traffic: InstanceTraffic | None = None
    monthly_limit_gb: float | None = None
    auto_stop_on_limit: bool = False
    note: str | None = None
    credential_id: int | None = None
    account_label: str | None = None
    root_password_saved: bool = False
    monitor_enabled: bool = False
    monitor_port: int = 443
    monitor_failure_threshold: int = 3
    monitor_cooldown_minutes: int = 360
    entry_failover_cooldown_minutes: int = 10
    entry_failover_max_changes_per_day: int = 12
    entry_last_failover_at: datetime | None = None
    auto_change_ip: bool = False
    monitor_status: str = "disabled"
    monitor_failures: int = 0
    monitor_last_checked_at: datetime | None = None
    monitor_last_change_at: datetime | None = None
    monitor_message: str | None = None
    xiaov2board_node_id: int | None = None
    xiaov2board_node_type: str | None = None
    active_entry_id: int | None = None
    active_entry: "EntryPointOut | None" = None


class InstanceCredentialsOut(BaseModel):
    root_password: str | None = None


class OperationLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    action: str
    region: str | None = None
    target: str | None = None
    status: str
    message: str | None = None
    created_at: datetime


class OperationLogListOut(BaseModel):
    items: list[OperationLogOut]
    total: int
    limit: int
    offset: int


class ConsistencyIssueOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    issue_type: str
    region: str | None = None
    instance_name: str | None = None
    node_type: str | None = None
    node_id: int | None = None
    entry_id: int | None = None
    object_label: str
    expected_value: str
    actual_value: str
    first_detected_at: datetime
    last_confirmed_at: datetime
    is_expected: bool
    expected_note: str | None = None
    expected_at: datetime | None = None


class ConsistencyIssueListOut(BaseModel):
    items: list[ConsistencyIssueOut]
    total: int
    unresolved_count: int
    orphan_exclude_tags: list[str]


class ConsistencyExpectedUpdate(BaseModel):
    note: str = Field(min_length=1, max_length=512)

    @field_validator("note")
    @classmethod
    def strip_note(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("备注不能为空")
        return normalized


class EntryPointBase(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    host: str = Field(min_length=1, max_length=255)
    service_port: int = Field(ge=1, le=65535)
    probe_port: int | None = Field(default=None, ge=1, le=65535)
    management_mode: Literal["direct", "dns"] = "direct"
    dnsmgr_domain_id: int | None = Field(default=None, ge=1)
    dnsmgr_record_id: str | None = Field(default=None, min_length=1, max_length=255)
    transport: Literal["tcp", "udp"] = "tcp"
    note: str | None = Field(default=None, max_length=255)

    @field_validator("name", "host")
    @classmethod
    def strip_required(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("不能为空")
        return normalized


class EntryPointCreate(EntryPointBase):
    pass


class EntryPointUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    host: str | None = Field(default=None, min_length=1, max_length=255)
    service_port: int | None = Field(default=None, ge=1, le=65535)
    probe_port: int | None = Field(default=None, ge=1, le=65535)
    management_mode: Literal["direct", "dns"] | None = None
    dnsmgr_domain_id: int | None = Field(default=None, ge=1)
    dnsmgr_record_id: str | None = Field(default=None, min_length=1, max_length=255)
    transport: Literal["tcp", "udp"] | None = None
    note: str | None = Field(default=None, max_length=255)


class EntryPointOut(EntryPointBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    status: str
    last_probe_at: datetime | None = None
    created_at: datetime


class EntryProbeLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    entry_id: int | None = None
    entry_name: str | None = None
    event: str
    level: str
    summary: str
    created_at: datetime


class EntryPoolConfigUpdate(BaseModel):
    log_retention_hours: int = Field(default=72, ge=1, le=8760)


class EntryPoolConfigOut(BaseModel):
    log_retention_hours: int = 72
    updated_at: datetime | None = None


class InstanceEntryUpdate(BaseModel):
    entry_id: int | None = Field(default=None, ge=1)
    manual_host: str | None = Field(default=None, min_length=1, max_length=255)
    manual_port: int | None = Field(default=None, ge=1, le=65535)

    @field_validator("manual_host")
    @classmethod
    def strip_manual_host(cls, value: str | None) -> str | None:
        return value.strip() if value is not None else None


class CreateInstanceResponse(BaseModel):
    name: str
    region: str
    credential_id: int | None = None
    static_ip_name: str | None = None
    message: str


class ChangeIpResponse(BaseModel):
    instance_name: str
    region: str
    old_ip: str | None = None
    new_ip: str | None = None
    static_ip_name: str
    message: str


class TrafficInstanceRow(BaseModel):
    region: str
    name: str
    credential_id: int | None = None
    account_label: str | None = None
    in_gb: float
    out_gb: float
    total_gb: float
    limit_gb: float | None = None
    over_limit: bool = False
    auto_stop_on_limit: bool = False
    year_month: str
    last_synced_at: datetime | None = None
    source: str = "AWS Lightsail Metrics"


class TrafficRegionRow(BaseModel):
    region: str
    total_gb: float
    instance_count: int


class TrafficSummary(BaseModel):
    year_month: str
    instances: list[TrafficInstanceRow]
    by_region: list[TrafficRegionRow]
    note: str = (
        "数据直接来自 AWS Lightsail NetworkIn/NetworkOut Metrics；"
        "套餐额度按入站+出站累计，最终费用以 AWS 账单为准"
    )


class ProbeResult(BaseModel):
    reachable: bool
    host: str
    port: int
    latency_ms: float | None = None
    message: str


class Xiaov2boardConfigUpdate(BaseModel):
    enabled: bool = True
    base_url: str = Field(min_length=1, max_length=512)
    admin_path: str = Field(min_length=1, max_length=128)
    email: str = Field(min_length=1, max_length=255)
    password: str | None = Field(default=None, min_length=1, max_length=1024)
    server_token: str | None = Field(default=None, min_length=1, max_length=2048)
    verify_ssl: bool = True
    orphan_exclude_tags: str = Field(default="relay", max_length=512)

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, value: str) -> str:
        from urllib.parse import urlsplit

        normalized = value.strip().rstrip("/")
        parsed = urlsplit(normalized)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("面板地址必须是完整的 http:// 或 https:// URL")
        if parsed.username or parsed.password:
            raise ValueError("面板地址中不能包含账号或密码")
        return normalized

    @field_validator("admin_path")
    @classmethod
    def normalize_admin_path(cls, value: str) -> str:
        normalized = value.strip().strip("/")
        if not normalized or "/" in normalized:
            raise ValueError("管理员路径只填写后台路径标识，不包含 /api/v1/")
        return normalized

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return value.strip()

    @field_validator("server_token")
    @classmethod
    def normalize_server_token(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("Server Token 不能为空")
        return normalized

    @field_validator("orphan_exclude_tags")
    @classmethod
    def normalize_orphan_exclude_tags(cls, value: str) -> str:
        tags: list[str] = []
        for item in value.replace("，", ",").split(","):
            tag = item.strip()
            if tag and tag not in tags:
                tags.append(tag)
        return ",".join(tags)


class Xiaov2boardConfigOut(BaseModel):
    configured: bool
    enabled: bool
    base_url: str
    admin_path: str
    email: str
    password_set: bool
    server_token_set: bool
    verify_ssl: bool
    orphan_exclude_tags: str
    source: str
    updated_at: datetime | None = None


class DnsRecordPoint(BaseModel):
    fqdn: str = Field(min_length=3, max_length=253)
    ip: str = Field(min_length=7, max_length=15)
    confirm_overwrite: bool = False


class DnsmgrConfigUpdate(BaseModel):
    enabled: bool = False
    base_url: str = Field(min_length=1, max_length=512)
    uid: int = Field(ge=1)
    apikey: str | None = Field(default=None, min_length=1, max_length=2048)

    @field_validator("base_url")
    @classmethod
    def validate_dnsmgr_base_url(cls, value: str) -> str:
        from urllib.parse import urlsplit

        normalized = value.strip().rstrip("/")
        parsed = urlsplit(normalized)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("dnsmgr 地址必须是完整的 http:// 或 https:// URL")
        if parsed.username or parsed.password:
            raise ValueError("dnsmgr 地址中不能包含账号或密码")
        return normalized

    @field_validator("apikey")
    @classmethod
    def normalize_dnsmgr_apikey(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("API Key 不能为空")
        return normalized


class DnsmgrConfigOut(BaseModel):
    configured: bool
    enabled: bool
    base_url: str
    uid: int | None = None
    apikey_set: bool
    updated_at: datetime | None = None


V2NodeProtocol = Literal[
    "shadowsocks", "vmess", "vless", "trojan", "tuic", "hysteria2", "anytls"
]
V2NodeNetwork = Literal["tcp", "ws", "grpc", "http", "httpupgrade", "xhttp"]
V2NodePort = int | str


def _normalize_v2node_port(value: Any) -> int | str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("port 必须是 1-65535 的单端口或起-止范围")
    if isinstance(value, int):
        if 1 <= value <= 65535:
            return value
        raise ValueError("port 必须是 1-65535 的单端口或起-止范围")
    if not isinstance(value, str):
        raise ValueError("port 必须是 1-65535 的单端口或起-止范围")
    text = value.strip()
    parts = text.split("-")
    if len(parts) not in {1, 2} or not all(part.isdigit() for part in parts):
        raise ValueError("port 必须是 1-65535 的单端口或起-止范围")
    ports = [int(part) for part in parts]
    if any(port < 1 or port > 65535 for port in ports) or (
        len(ports) == 2 and ports[0] > ports[1]
    ):
        raise ValueError("port 必须是 1-65535 的单端口或起-止范围")
    return ports[0] if len(ports) == 1 else f"{ports[0]}-{ports[1]}"


class V2NodeFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    group_id: list[int] | None = None
    name: str | None = Field(default=None, min_length=1, max_length=255)
    host: str | None = Field(default=None, min_length=1, max_length=255)
    port: V2NodePort | None = None
    server_port: int | None = Field(default=None, ge=1, le=65535)
    protocol: V2NodeProtocol | None = None
    tls: Literal[0, 1, 2] | None = None
    network: V2NodeNetwork | None = None
    disable_sni: Literal[0, 1] | None = None
    zero_rtt_handshake: Literal[0, 1] | None = None
    rate: float | None = None
    route_id: int | None = None
    parent_id: int | None = None
    listen_ip: str | None = Field(default=None, max_length=255)
    tls_settings: dict[str, Any] | None = None
    flow: str | None = None
    network_settings: dict[str, Any] | None = None
    trusted_x_forwarded_for: list[str] | None = None
    encryption: str | None = None
    encryption_settings: dict[str, Any] | None = None
    udp_relay_mode: str | None = None
    congestion_control: str | None = None
    cipher: str | None = None
    up_mbps: int | None = Field(default=None, ge=0)
    down_mbps: int | None = Field(default=None, ge=0)
    obfs: str | None = None
    obfs_password: str | None = None
    padding_scheme: Any | None = None
    tags: list[str] | None = None
    show: Literal[0, 1] | None = None
    sort: int | None = None

    @field_validator("group_id")
    @classmethod
    def validate_group_ids(cls, value: list[int] | None) -> list[int] | None:
        if value is not None and (not value or any(item < 1 for item in value)):
            raise ValueError("group_id 必须是非空的正整数数组")
        return value

    @field_validator("port", mode="before")
    @classmethod
    def validate_client_port(cls, value: Any) -> int | str | None:
        return _normalize_v2node_port(value)

    @model_validator(mode="after")
    def validate_port_range_protocol(self) -> "V2NodeFields":
        if (
            isinstance(self.port, str)
            and "-" in self.port
            and self.protocol is not None
            and self.protocol not in {"hysteria2", "tuic"}
        ):
            raise ValueError("客户端端口范围只允许用于 hysteria2 或 tuic")
        return self


class V2NodeCreate(V2NodeFields):
    group_id: list[int]
    name: str = Field(min_length=1, max_length=255)
    host: str = Field(min_length=1, max_length=255)
    port: V2NodePort
    server_port: int = Field(ge=1, le=65535)
    protocol: V2NodeProtocol
    tls: Literal[0, 1, 2]
    network: V2NodeNetwork | None = None
    disable_sni: Literal[0, 1]
    zero_rtt_handshake: Literal[0, 1]
    rate: float


class V2NodeUpdate(V2NodeFields):
    pass


def v2node_create_submit_contract() -> dict[str, list[str]]:
    """Expose the accepted and 0/1 fields from the actual request schema."""
    schema = V2NodeCreate.model_json_schema()

    def enum_values(fragment: Any) -> set[Any]:
        if not isinstance(fragment, dict):
            return set()
        values = set(fragment.get("enum") or [])
        for key in ("anyOf", "oneOf", "allOf"):
            for item in fragment.get(key) or []:
                values.update(enum_values(item))
        return values

    properties = schema.get("properties") or {}
    return {
        "fields": list(V2NodeCreate.model_fields),
        "binary_fields": [
            name
            for name, definition in properties.items()
            if enum_values(definition) == {0, 1}
        ],
    }


class V2NodeBatchDelete(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=100)

    @field_validator("ids")
    @classmethod
    def validate_ids(cls, value: list[int]) -> list[int]:
        if any(item < 1 for item in value):
            raise ValueError("节点 ID 必须是正整数")
        return list(dict.fromkeys(value))


class SniEntryCreate(BaseModel):
    domain: str = Field(min_length=1, max_length=253)
    note: str | None = Field(default=None, max_length=255)


class SniBatchCreate(BaseModel):
    domains: list[str] = Field(min_length=1)
    note: str | None = Field(default=None, max_length=255)


class SniBatchIds(BaseModel):
    ids: list[int] = Field(min_length=1)

    @field_validator("ids")
    @classmethod
    def validate_ids(cls, value: list[int]) -> list[int]:
        if any(item < 1 for item in value):
            raise ValueError("SNI ID 必须是正整数")
        return list(dict.fromkeys(value))


class SniBatchCnReachabilityUpdate(SniBatchIds):
    cn_reachable: bool | None = None


class SniBatchResult(BaseModel):
    domain: str | None = None
    id: int | None = None
    status: Literal["added", "skipped", "invalid", "deleted", "failed"]
    reason: str


class SniCnReachabilityUpdate(BaseModel):
    cn_reachable: bool | None = None


class SniBindingUpdate(BaseModel):
    node_id: int = Field(ge=1)
    node_type: Literal["v2node"] = "v2node"
    takeover: bool = False


class SniEntryOut(BaseModel):
    id: int
    user_id: int
    domain: str
    note: str | None = None
    tls13_ok: bool | None = None
    http2_ok: bool | None = None
    is_redirect: bool | None = None
    ocsp_stapling: bool | None = None
    reachable_from_host: bool | None = None
    chain_valid: bool | None = None
    chain_issue: str | None = None
    latency_ms: float | None = None
    cert_expires_at: datetime | None = None
    last_checked_at: datetime | None = None
    check_error: str | None = None
    cn_reachable: bool | None = None
    cn_marked_at: datetime | None = None
    bound_node_id: int | None = None
    bound_node_type: str | None = None
    automatic_ok: bool | None = None
    qualified: bool = False
    qualification_status: Literal["unverified", "cn_unverified", "qualified", "unqualified"]


class NotificationConfigUpdate(BaseModel):
    enabled: bool = False
    provider: str = Field(default="generic", pattern="^(generic|telegram|bark|wecom)$")
    webhook_url: str | None = Field(default=None, min_length=8, max_length=2048)

    @field_validator("webhook_url")
    @classmethod
    def validate_webhook_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        from urllib.parse import urlsplit

        normalized = value.strip()
        parsed = urlsplit(normalized)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("Webhook 必须是完整的 http:// 或 https:// URL")
        return normalized


class NotificationConfigOut(BaseModel):
    configured: bool
    enabled: bool
    provider: str
    webhook_url_set: bool
    updated_at: datetime | None = None


class MetricPoint(BaseModel):
    timestamp: datetime
    network_in_bytes: float
    network_out_bytes: float


class MetricsSeries(BaseModel):
    region: str
    name: str
    period: str
    points: list[MetricPoint]


class RegionOut(BaseModel):
    name: str
    display_name: str
    continent_code: str | None = None


class BundleOut(BaseModel):
    bundle_id: str
    name: str
    price: float | None = None
    cpu_count: int | None = None
    ram_size_in_gb: float | None = None
    disk_size_in_gb: int | None = None
    transfer_per_month_in_gb: int | None = None
    power: int | None = None
    is_active: bool = True
    supported_platforms: list[str] = []


class BlueprintOut(BaseModel):
    blueprint_id: str
    name: str
    group: str | None = None
    type: str | None = None
    platform: str | None = None
    version: str | None = None
    is_active: bool = True


class MessageOut(BaseModel):
    message: str


class OperationResult(BaseModel):
    message: str
    region: str
    name: str


TokenResponse.model_rebuild()
