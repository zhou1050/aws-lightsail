from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    secret_key: str = "dev-insecure-secret-change-me"
    encryption_key: str = ""
    admin_username: str = "admin"
    admin_password: str = "change-me-before-first-start"
    database_url: str = "sqlite:////data/app.db"
    komari_url: str = ""
    komari_fake_ip_host: str = ""
    komari_api_key: SecretStr = SecretStr("")
    health_notifications_enabled: bool = False
    health_rules_enabled: bool = True
    program_scan_enabled: bool = True
    task_worker_enabled: bool = True
    task_parallelism: int = Field(default=4, ge=1, le=16)
    collect_interval_minutes: int = 5
    instance_cache_ttl_seconds: int = 60
    ip_monitor_interval_minutes: int = 2
    ip_probe_timeout_seconds: int = 5
    ip_monitor_max_changes_per_day: int = 1
    operation_log_retention_days: int = 90
    sni_dns_resolver_url: str = "https://cloudflare-dns.com/dns-query"
    xiaov2board_node_cache_ttl_seconds: int = 60
    xiaov2board_auth_cache_ttl_seconds: int = 600
    xiaov2board_url: str = ""
    xiaov2board_admin_path: str = ""
    xiaov2board_email: str = ""
    xiaov2board_password: str = ""
    xiaov2board_verify_ssl: bool = True
    cors_origins: str = ""
    access_token_expire_minutes: int = 60 * 24 * 7  # 7 days
    jwt_algorithm: str = "HS256"

    @property
    def cors_origin_list(self) -> list[str]:
        if not self.cors_origins.strip():
            # 默认覆盖本地开发与 Docker 访问来源；生产同源反代不依赖 CORS
            return [
                "http://localhost:5173",
                "http://127.0.0.1:5173",
                "http://localhost:8080",
                "http://127.0.0.1:8080",
            ]
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
