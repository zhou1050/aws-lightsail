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
    retry_only_if_missing: bool = False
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
    # AWS Lightsail userData；持久化到 InstanceSetting，换机时原样复制给新实例
    startup_script: str | None = Field(default=None, max_length=14000)
    startup_script_mode: str = Field(default="once", pattern="^(once|every_boot)$")
    # 覆盖全局变量的单实例变量；脚本留空时跟随全局默认模板
    startup_variables: dict[str, str] | None = None
    # 可选：创建完成后同时绑定一个现有面板节点（节点参数本身在面板上维护）
    xiaov2board_node_id: int | None = Field(default=None, ge=1)
    xiaov2board_node_type: str | None = Field(
        default=None,
        pattern="^(shadowsocks|vmess|vless|trojan|tuic|hysteria|anytls|v2node)$",
    )
    takeover_bound_node: bool = False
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
    # 开机脚本要跑多久才会监听端口因机而异；REALITY 通常 2-3 分钟，要签证书的可能更久。
    # 上限受 nginx 读超时（20 分钟）限制。
    ready_timeout_minutes: int = Field(default=10, ge=1, le=15)
    # 没有任何开机脚本（实例自己的和全局默认模板都没有）时，新机是一台空机器，默认拒绝。
    allow_empty_startup_script: bool = False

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
    auto_change_ip: bool | None = None
    xiaov2board_node_id: int | None = Field(default=None, ge=1)
    xiaov2board_node_type: str | None = Field(
        default=None,
        pattern="^(shadowsocks|vmess|vless|trojan|tuic|hysteria|anytls|v2node)$",
    )
    startup_script: str | None = Field(default=None, max_length=14000)
    startup_script_mode: str | None = Field(default=None, pattern="^(once|every_boot)$")
    startup_variables: dict[str, str] | None = None


class BatchTrafficLimitItem(BaseModel):
    credential_id: int = Field(gt=0)
    region: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=255)
    monthly_limit_gb: float = Field(gt=0, allow_inf_nan=False)
    auto_stop_on_limit: bool


class BatchTrafficLimitsUpdate(BaseModel):
    items: list[BatchTrafficLimitItem] = Field(min_length=1, max_length=500)


class BatchTrafficLimitsOut(BaseModel):
    items: list[BatchTrafficLimitItem]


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
    monthly_transfer_gb: float | None = None
    cpu_count: int | None = None
    ram_size_gb: float | None = None
    disks: list[dict] = Field(default_factory=list)
    name: str
    region: str
    availability_zone: str | None = None
    state: str
    public_ip: str | None = None
    last_known_public_ip: str | None = None
    last_known_ip_seen_at: datetime | None = None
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
    login_status: str = "unchecked"
    login_message: str | None = None
    login_checked_at: datetime | None = None
    login_checked_ip: str | None = None
    monitor_enabled: bool = False
    monitor_port: int = 443
    monitor_failure_threshold: int = 3
    monitor_cooldown_minutes: int = 360
    auto_change_ip: bool = False
    monitor_status: str = "disabled"
    monitor_failures: int = 0
    monitor_last_checked_at: datetime | None = None
    monitor_last_change_at: datetime | None = None
    monitor_message: str | None = None
    xiaov2board_node_id: int | None = None
    xiaov2board_node_type: str | None = None
    startup_script: str | None = None
    startup_script_mode: str | None = None
    startup_script_pending: bool = False
    startup_variables: dict[str, str] | None = None
    # "instance"=实例自己的脚本；"default"=跟随全局默认模板；None=没有任何开机脚本
    startup_script_source: str | None = None


class InstanceCredentialsOut(BaseModel):
    root_password: str | None = None


class OrganizationAccountCreate(BaseModel):
    account_name: str = Field(min_length=1, max_length=50, pattern=r"^[\x20-\x7e]+$")
    email: str = Field(min_length=6, max_length=64)
    confirm_billing: bool = False

    @field_validator("account_name")
    @classmethod
    def strip_account_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("账户名称不能为空")
        return value

    @field_validator("email")
    @classmethod
    def validate_account_email(cls, value: str) -> str:
        import re

        value = value.strip()
        if not value.isascii() or value.count("@") != 1:
            raise ValueError("请填写有效的 ASCII 邮箱地址")
        local, domain = value.split("@")
        forbidden = {chr(34), chr(39), chr(92)} | set("()<>[]:;,|%&")
        if not local or local.startswith(".") or any(ch.isspace() or ch in forbidden for ch in local):
            raise ValueError("邮箱本地部分不符合 AWS 规则")
        if "." not in domain or not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?", domain):
            raise ValueError("邮箱域名不符合 AWS 规则")
        return value


class AccountPlanUpgradeRequest(BaseModel):
    confirm_paid: bool = False


class InstancePasswordUpdate(BaseModel):
    new_password: str = Field(min_length=8, max_length=64)
    current_password: str | None = Field(default=None, max_length=256)
    use_temporary_key: bool = False


class InstanceExecRequest(BaseModel):
    command: str = Field(min_length=1, max_length=8000)
    timeout_seconds: int = Field(default=30, ge=1, le=300)

    @field_validator("command")
    @classmethod
    def _no_nul(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("命令不能包含空字符")
        if not value.strip():
            raise ValueError("命令不能为空")
        return value


class InstanceExecOut(BaseModel):
    audit_saved: bool = True
    exit_status: int | None = None
    stdout: str = ""
    stderr: str = ""
    truncated: bool = False
    timed_out: bool = False
    duration_ms: int = 0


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


class CreateInstanceResponse(BaseModel):
    name: str
    region: str
    credential_id: int | None = None
    static_ip_name: str | None = None
    firewall_ok: bool = True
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


class InstancePasswordUpdateResult(OperationResult):
    password_verified: bool


TokenResponse.model_rebuild()


class StartupTemplateOut(BaseModel):
    script: str | None = None
    mode: str = "once"
    variables: dict[str, str] = Field(default_factory=dict)
    builtin_variables: dict[str, str] = Field(default_factory=dict)
    recommended_template: str = ""
    examples: list[dict[str, str]] = Field(default_factory=list)
    updated_at: datetime | None = None


class StartupTemplateUpdate(BaseModel):
    script: str | None = Field(default=None, max_length=14000)
    mode: str = Field(default="once", pattern="^(once|every_boot)$")
    variables: dict[str, str] = Field(default_factory=dict)


class IpChangePlanOut(BaseModel):
    """换 IP 时这台实例的节点地址会怎么联动（只读预检，不改任何东西）。"""

    bound: bool = False
    node_id: int | None = None
    host: str | None = None
    mode: str | None = None  # "panel"=改面板 host；"dns"=改 dnsmgr A 记录
    ok: bool = False
    message: str = ""


class QuotaCaseCloseRequest(BaseModel):
    region: str = Field(pattern=r"^[a-z]{2}(?:-[a-z]+)+-\d+$", max_length=40)
    confirm_close: bool = False


class QuotaIncreaseRequest(BaseModel):
    region: str = Field(pattern=r"^[a-z]{2}(?:-[a-z]+)+-\d+$", max_length=40)
    quota_code: str = Field(pattern=r"^[a-zA-Z][a-zA-Z0-9-]{1,127}$")
    desired_value: float = Field(gt=0, le=10_000_000_000, allow_inf_nan=False)
    confirm_submit: bool = False


class InstanceResetRequest(BaseModel):
    new_instance_name: str = Field(min_length=2, max_length=64, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9-]*$")
    blueprint_id: str = Field(min_length=1, max_length=128)
    bundle_id: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=8, max_length=64)
    keep_static_ip: bool = False
    confirm_reset: bool = False

    @field_validator("password")
    @classmethod
    def reset_password_valid(cls, value: str) -> str:
        if value != value.strip() or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
            raise ValueError("密码不能有首尾空格或控制字符")
        return value


class InstancePasswordVerify(BaseModel):
    new_password: str = Field(min_length=8, max_length=64)

    @field_validator("new_password")
    @classmethod
    def valid_password(cls, value: str) -> str:
        if value != value.strip() or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
            raise ValueError("密码不能有首尾空格或控制字符")
        return value


class InstanceLoginTest(BaseModel):
    password: str | None = Field(default=None, min_length=1, max_length=256)

    @field_validator("password")
    @classmethod
    def password_has_no_controls(cls, value: str | None) -> str | None:
        if value and any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
            raise ValueError("密码不能包含控制字符")
        return value


class InteractiveExecRequest(BaseModel):
    command: str = Field(min_length=1, max_length=8000)
    timeout_seconds: int = Field(default=600, ge=10, le=1200)


class QuotaCaseMessageRequest(BaseModel):
    region: str = Field(pattern=r"^[a-z]{2}(?:-[a-z]+)+-\d+$", max_length=40)
    message: str = Field(min_length=1, max_length=8000)
    confirm_send: bool = False
