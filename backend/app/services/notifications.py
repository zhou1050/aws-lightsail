"""Small outbound webhook adapter for operational events."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import httpx
from sqlalchemy.exc import SQLAlchemyError

from app.database import SessionLocal
from app.models import NotificationConfig
from app.security import decrypt_secret

logger = logging.getLogger(__name__)


class NotificationError(RuntimeError):
    pass


@dataclass(frozen=True)
class RuntimeNotificationConfig:
    provider: str
    webhook_url: str


def runtime_config() -> RuntimeNotificationConfig | None:
    db = SessionLocal()
    try:
        row = db.query(NotificationConfig).filter(NotificationConfig.id == 1).first()
        if row is None or not row.enabled:
            return None
        return RuntimeNotificationConfig(
            provider=row.provider,
            webhook_url=decrypt_secret(row.webhook_url_enc),
        )
    except SQLAlchemyError:
        return None
    except RuntimeError as exc:
        raise NotificationError(f"通知地址解密失败: {exc}") from exc
    finally:
        db.close()


def _deliver(
    config: RuntimeNotificationConfig,
    event: str,
    title: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> None:
    content = f"{title}\n{message}"
    if config.provider == "wecom":
        payload: dict[str, Any] = {"msgtype": "text", "text": {"content": content}}
    elif config.provider == "telegram":
        payload = {"text": content}
    elif config.provider == "bark":
        payload = {"title": title, "body": message, "group": "Lightsail"}
    else:
        payload = {
            "event": event,
            "title": title,
            "message": message,
            "details": details or {},
        }
    try:
        response = httpx.post(config.webhook_url, json=payload, timeout=10)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        raise NotificationError(f"Webhook 请求失败: {exc}") from exc


def send_notification(
    event: str,
    title: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> bool:
    """Best effort: operational actions must not fail because a webhook is unavailable."""
    try:
        config = runtime_config()
        if config is None:
            return False
        _deliver(config, event, title, message, details)
        return True
    except Exception:  # noqa: BLE001
        logger.exception("发送事件通知失败 event=%s", event)
        return False


def test_notification() -> None:
    config = runtime_config()
    if config is None:
        raise NotificationError("通知尚未启用或未配置")
    _deliver(config, "test", "Lightsail 通知测试", "Webhook 连接正常")
