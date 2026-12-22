from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    monthly_limit_gb: Mapped[float | None] = mapped_column(Float, nullable=True)
    # 用户级默认：新建实例设置时的默认勾选，不强制所有实例
    auto_stop_on_limit_default: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    credentials: Mapped[list["AwsCredential"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    instance_settings: Mapped[list["InstanceSetting"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    traffic_usages: Mapped[list["TrafficUsage"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    operation_logs: Mapped[list["OperationLog"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    consistency_issues: Mapped[list["ConsistencyIssue"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    sni_entries: Mapped[list["SniEntry"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )

    @property
    def has_credentials(self) -> bool:
        return bool(self.credentials)

    @property
    def default_credential(self) -> "AwsCredential | None":
        if not self.credentials:
            return None
        for c in self.credentials:
            if c.is_default:
                return c
        return self.credentials[0]


class AwsCredential(Base):
    __tablename__ = "aws_credentials"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    access_key_id_enc: Mapped[str] = mapped_column(Text, nullable=False)
    secret_access_key_enc: Mapped[str] = mapped_column(Text, nullable=False)
    account_label: Mapped[str | None] = mapped_column(String(128), nullable=True)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    last_validated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Lightsail Service Quotas：Instances 配额单位为 vCPU/Region（社区常称 5V/8V/32V）
    vcpu_quota: Mapped[float | None] = mapped_column(Float, nullable=True)
    vcpu_tier: Mapped[str | None] = mapped_column(String(32), nullable=True)
    static_ip_quota: Mapped[float | None] = mapped_column(Float, nullable=True)
    used_vcpu: Mapped[float | None] = mapped_column(Float, nullable=True)
    used_instance_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    quota_region: Mapped[str | None] = mapped_column(String(32), nullable=True)
    quota_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    quota_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    user: Mapped[User] = relationship(back_populates="credentials")
    instance_settings: Mapped[list["InstanceSetting"]] = relationship(back_populates="credential")
    traffic_usages: Mapped[list["TrafficUsage"]] = relationship(back_populates="credential")


class InstanceSetting(Base):
    __tablename__ = "instance_settings"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "credential_id", "region", "instance_name", name="uq_instance_setting"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    credential_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("aws_credentials.id", ondelete="CASCADE"), nullable=True, index=True
    )
    region: Mapped[str] = mapped_column(String(32), nullable=False)
    instance_name: Mapped[str] = mapped_column(String(128), nullable=False)
    external_host: Mapped[str | None] = mapped_column(String(255), nullable=True)
    monthly_limit_gb: Mapped[float | None] = mapped_column(Float, nullable=True)
    # 勾选后超限才自动关机；默认 False 仅告警
    auto_stop_on_limit: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    traffic_alert_year_month: Mapped[str | None] = mapped_column(String(7), nullable=True)
    traffic_alert_level: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    root_password_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    monitor_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    monitor_port: Mapped[int] = mapped_column(Integer, default=443, nullable=False)
    monitor_failure_threshold: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    monitor_cooldown_minutes: Mapped[int] = mapped_column(Integer, default=360, nullable=False)
    auto_change_ip: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    monitor_status: Mapped[str] = mapped_column(String(32), default="disabled", nullable=False)
    monitor_failures: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    monitor_last_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    monitor_last_change_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    monitor_message: Mapped[str | None] = mapped_column(String(512), nullable=True)
    xiaov2board_node_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    xiaov2board_node_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # 自动换 IP 后「新 IP 验证失败」的连续次数；≥2 时熔断，避免把防火墙/服务故障当成被封反复换 IP
    rotation_verify_failures: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # 独立开机脚本（Fernet 加密存储）：换机时复制给新实例；只在创建/换机注入 userData 时使用，
    # 编辑后不会自动重新推送到已运行的实例上。
    startup_script: Mapped[str | None] = mapped_column(Text, nullable=True)
    startup_script_mode: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # 上次注入实例 userData 的脚本哈希；与当前脚本不同说明编辑尚未应用到运行中的实例
    startup_script_applied_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # 单实例覆盖的自定义变量（Fernet 加密的 JSON 对象），与全局变量合并，实例优先
    startup_variables: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    user: Mapped[User] = relationship(back_populates="instance_settings")
    credential: Mapped[AwsCredential | None] = relationship(back_populates="instance_settings")


class SniEntry(Base):
    __tablename__ = "sni_entries"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    domain: Mapped[str] = mapped_column(String(253), unique=True, nullable=False, index=True)
    note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    tls13_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    http2_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    is_redirect: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    ocsp_stapling: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    reachable_from_host: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    chain_valid: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    chain_issue: Mapped[str | None] = mapped_column(String(255), nullable=True)
    latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    cert_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    check_error: Mapped[str | None] = mapped_column(String(512), nullable=True)
    cn_reachable: Mapped[bool | None] = mapped_column(Boolean, nullable=True, default=None)
    cn_marked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    user: Mapped[User] = relationship(back_populates="sni_entries")


class TrafficUsage(Base):
    __tablename__ = "traffic_usage"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "credential_id",
            "region",
            "instance_name",
            "year_month",
            name="uq_traffic_usage",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    credential_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("aws_credentials.id", ondelete="CASCADE"), nullable=False, index=True
    )
    region: Mapped[str] = mapped_column(String(32), nullable=False)
    instance_name: Mapped[str] = mapped_column(String(128), nullable=False)
    year_month: Mapped[str] = mapped_column(String(7), nullable=False)  # YYYY-MM
    network_in_bytes: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    network_out_bytes: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    last_synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    user: Mapped[User] = relationship(back_populates="traffic_usages")
    credential: Mapped[AwsCredential] = relationship(back_populates="traffic_usages")


class OperationLog(Base):
    __tablename__ = "operation_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    region: Mapped[str | None] = mapped_column(String(32), nullable=True)
    target: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="success")
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    user: Mapped[User] = relationship(back_populates="operation_logs")


class ConsistencyIssue(Base):
    __tablename__ = "consistency_issues"
    __table_args__ = (
        UniqueConstraint("user_id", "issue_key", name="uq_consistency_issue_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    issue_key: Mapped[str] = mapped_column(String(255), nullable=False)
    issue_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    region: Mapped[str | None] = mapped_column(String(32), nullable=True)
    instance_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    node_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    node_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    entry_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    object_label: Mapped[str] = mapped_column(String(255), nullable=False)
    expected_value: Mapped[str] = mapped_column(Text, nullable=False)
    actual_value: Mapped[str] = mapped_column(Text, nullable=False)
    first_detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False, index=True
    )
    last_confirmed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    is_expected: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    expected_note: Mapped[str | None] = mapped_column(String(512), nullable=True)
    expected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped[User] = relationship(back_populates="consistency_issues")


class Xiaov2boardConfig(Base):
    """管理员维护的 Xiaov2board 连接配置；密码和 Server Token 均加密保存。"""

    __tablename__ = "xiaov2board_config"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    base_url: Mapped[str] = mapped_column(String(512), nullable=False)
    admin_path: Mapped[str] = mapped_column(String(128), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    password_enc: Mapped[str] = mapped_column(Text, nullable=False)
    server_token_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    verify_ssl: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    orphan_exclude_tags: Mapped[str] = mapped_column(
        String(512), default="relay", nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class StartupScriptDefault(Base):
    """全局默认开机脚本模板与自定义变量；实例没有自己的脚本时使用它。加密保存。"""

    __tablename__ = "startup_script_default"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    script_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    mode: Mapped[str] = mapped_column(String(16), default="once", nullable=False)
    variables_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class DnsmgrConfig(Base):
    """Single-admin dnsmgr actuator config; API key is encrypted at rest."""

    __tablename__ = "dnsmgr_config"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    base_url: Mapped[str] = mapped_column(String(512), nullable=False)
    uid: Mapped[int] = mapped_column(Integer, nullable=False)
    apikey_enc: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class NotificationConfig(Base):
    """单管理员部署使用的事件通知 webhook。URL 可能含 token，因此加密保存。"""

    __tablename__ = "notification_config"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    provider: Mapped[str] = mapped_column(String(32), default="generic", nullable=False)
    webhook_url_enc: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class InstanceLoginCheck(Base):
    __tablename__ = "instance_login_checks"
    __table_args__ = (UniqueConstraint("user_id", "credential_id", "region", "instance_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    credential_id: Mapped[int] = mapped_column(ForeignKey("aws_credentials.id", ondelete="CASCADE"), nullable=False, index=True)
    region: Mapped[str] = mapped_column(String(32), nullable=False)
    instance_name: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    message: Mapped[str] = mapped_column(String(512), nullable=False)
    checked_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    password_stamp: Mapped[str] = mapped_column(String(64), nullable=False)
    instance_stamp: Mapped[str] = mapped_column(String(256), nullable=False)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class DailyTrafficUsage(Base):
    __tablename__ = "daily_traffic_usage"
    __table_args__ = (UniqueConstraint("user_id", "credential_id", "region", "instance_name", "usage_day"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    credential_id: Mapped[int] = mapped_column(ForeignKey("aws_credentials.id", ondelete="CASCADE"), nullable=False, index=True)
    region: Mapped[str] = mapped_column(String(32), nullable=False)
    instance_name: Mapped[str] = mapped_column(String(128), nullable=False)
    usage_day: Mapped[str] = mapped_column(String(10), nullable=False, index=True)
    network_in_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    network_out_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    last_synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class AccountBillingSnapshot(Base):
    __tablename__ = "account_billing_snapshots"
    __table_args__ = (UniqueConstraint("user_id", "credential_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    credential_id: Mapped[int] = mapped_column(ForeignKey("aws_credentials.id", ondelete="CASCADE"), nullable=False)
    credential_stamp: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class InstanceKnownIp(Base):
    """Display-only history; never use this address as a connection target."""
    __tablename__ = "instance_known_ips"
    __table_args__ = (UniqueConstraint("user_id", "credential_id", "region", "instance_name"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    credential_id: Mapped[int] = mapped_column(ForeignKey("aws_credentials.id", ondelete="CASCADE"), nullable=False)
    region: Mapped[str] = mapped_column(String(32), nullable=False)
    instance_name: Mapped[str] = mapped_column(String(128), nullable=False)
    instance_stamp: Mapped[str] = mapped_column(String(256), nullable=False)
    public_ip: Mapped[str] = mapped_column(String(64), nullable=False)
    seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class SavedBatchScript(Base):
    __tablename__ = "saved_batch_scripts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(60), nullable=False)
    # Keep the initial physical column name for existing installations. Content is plain text.
    command: Mapped[str] = mapped_column("command_enc", Text, nullable=False)
    timeout_seconds: Mapped[int] = mapped_column(Integer, default=60)
    concurrency: Mapped[int] = mapped_column(Integer, default=3)


class ServerOpsProfile(Base):
    __tablename__ = "server_ops_profiles"
    id: Mapped[int] = mapped_column(primary_key=True)
    setting_id: Mapped[int] = mapped_column(ForeignKey("instance_settings.id", ondelete="CASCADE"), unique=True)
    enrolled_host: Mapped[str] = mapped_column(String(255))
    ssh_port: Mapped[int]
    ssh_user: Mapped[str] = mapped_column(String(64))
    password_enc: Mapped[str | None] = mapped_column(Text)
    fingerprint: Mapped[str] = mapped_column(String(64))
    aws_auth: Mapped[str] = mapped_column(String(8))
    scheduled: Mapped[bool] = mapped_column(default=False)
    tls_json: Mapped[str] = mapped_column(Text, default="[]")
    summary_json: Mapped[str | None] = mapped_column(Text)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
