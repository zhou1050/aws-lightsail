"""Xiaov2board admin API adapter for AWS↔panel node linkage (read + IP/enable/delete only)."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Callable, TypeVar

import httpx
from sqlalchemy.exc import SQLAlchemyError

from app.config import get_settings
from app.database import SessionLocal
from app.models import Xiaov2boardConfig
from app.security import decrypt_secret
from app.services import xiaov2board_cache


SUPPORTED_NODE_TYPES = {
    "shadowsocks",
    "vmess",
    "vless",
    "trojan",
    "tuic",
    "hysteria",
    "anytls",
    "v2node",
}

V2NODE_REQUIRED_FIELDS = frozenset(
    {
        "group_id",
        "name",
        "host",
        "port",
        "server_port",
        "protocol",
        "tls",
        "network",
        "disable_sni",
        "zero_rtt_handshake",
        "rate",
    }
)
V2NODE_OPTIONAL_FIELDS = frozenset(
    {
        "route_id",
        "parent_id",
        "listen_ip",
        "tls_settings",
        "flow",
        "network_settings",
        "trusted_x_forwarded_for",
        "encryption",
        "encryption_settings",
        "udp_relay_mode",
        "congestion_control",
        "cipher",
        "up_mbps",
        "down_mbps",
        "obfs",
        "obfs_password",
        "padding_scheme",
        "tags",
        "show",
        "sort",
    }
)
V2NODE_FIELDS = V2NODE_REQUIRED_FIELDS | V2NODE_OPTIONAL_FIELDS
_GENERATED_KEY_NAMES = frozenset(
    {"privatekey", "publickey", "echkey", "echconfig", "keypair"}
)


class Xiaov2boardError(RuntimeError):
    pass


_T = TypeVar("_T")


def _exception_message(exc: Exception) -> str:
    """Preserve Laravel's validation response when httpx raises on 4xx/5xx."""
    message = str(exc)
    if not isinstance(exc, httpx.HTTPStatusError):
        return message

    response_detail = ""
    try:
        payload = exc.response.json()
    except (ValueError, TypeError):
        payload = None
    if isinstance(payload, dict):
        details: list[str] = []
        panel_message = payload.get("message")
        if panel_message:
            details.append(str(panel_message))
        errors = payload.get("errors")
        if isinstance(errors, dict):
            for field, values in errors.items():
                if isinstance(values, list):
                    value_text = ", ".join(str(value) for value in values)
                else:
                    value_text = str(values)
                details.append(f"{field}: {value_text}")
        elif errors:
            details.append(str(errors))
        response_detail = "; ".join(details)
    if not response_detail:
        response_detail = exc.response.text.strip()
    if response_detail and response_detail not in message:
        return f"{message}; 面板响应: {response_detail[:4000]}"
    return message


@dataclass(frozen=True)
class RuntimeConfig:
    enabled: bool
    base_url: str
    admin_path: str
    email: str
    password: str
    verify_ssl: bool
    source: str
    server_token: str = field(default="", repr=False)

    @property
    def configured(self) -> bool:
        return self.enabled and all(
            value.strip() for value in (self.base_url, self.admin_path, self.email, self.password)
        )


def _environment_config() -> RuntimeConfig:
    settings = get_settings()
    return RuntimeConfig(
        enabled=True,
        base_url=settings.xiaov2board_url.rstrip("/"),
        admin_path=settings.xiaov2board_admin_path.strip("/"),
        email=settings.xiaov2board_email.strip(),
        password=settings.xiaov2board_password,
        verify_ssl=settings.xiaov2board_verify_ssl,
        source="environment",
        server_token="",
    )


def runtime_config() -> RuntimeConfig:
    """数据库配置优先；没有数据库记录时兼容旧版环境变量。"""
    db = SessionLocal()
    try:
        row = db.query(Xiaov2boardConfig).filter(Xiaov2boardConfig.id == 1).first()
    except SQLAlchemyError:
        row = None
    finally:
        db.close()
    if row is None:
        return _environment_config()
    try:
        password = decrypt_secret(row.password_enc)
        server_token_enc = getattr(row, "server_token_enc", None)
        server_token = decrypt_secret(server_token_enc) if server_token_enc else ""
    except RuntimeError as exc:
        raise Xiaov2boardError(f"Xiaov2board 密钥解密失败: {exc}") from exc
    return RuntimeConfig(
        enabled=bool(row.enabled),
        base_url=row.base_url.rstrip("/"),
        admin_path=row.admin_path.strip("/"),
        email=row.email.strip(),
        password=password,
        verify_ssl=bool(row.verify_ssl),
        source="database",
        server_token=server_token,
    )


def is_configured() -> bool:
    try:
        return runtime_config().configured
    except Xiaov2boardError:
        return False


def _cache_key(config: RuntimeConfig) -> xiaov2board_cache.CacheKey:
    password_digest = hashlib.sha256(config.password.encode("utf-8")).hexdigest()
    return (
        config.base_url,
        config.admin_path,
        config.email,
        password_digest,
        config.verify_ssl,
    )


def _auth(
    client: httpx.Client, config: RuntimeConfig, *, force_refresh: bool = False
) -> str:
    if not config.configured:
        raise Xiaov2boardError("Xiaov2board 尚未启用或配置不完整")
    cache_key = _cache_key(config)
    ttl_seconds = get_settings().xiaov2board_auth_cache_ttl_seconds
    if not force_refresh:
        snapshot = xiaov2board_cache.get_auth_snapshot(cache_key)
        if snapshot and xiaov2board_cache.is_fresh(snapshot.refreshed_at, ttl_seconds):
            return snapshot.auth_data

    with xiaov2board_cache.auth_refresh_lock():
        if not force_refresh:
            snapshot = xiaov2board_cache.get_auth_snapshot(cache_key)
            if snapshot and xiaov2board_cache.is_fresh(
                snapshot.refreshed_at, ttl_seconds
            ):
                return snapshot.auth_data
        try:
            response = client.post(
                f"{config.base_url}/api/v1/passport/auth/login",
                json={
                    "email": config.email,
                    "password": config.password,
                },
            )
            response.raise_for_status()
            auth_data = (
                ((response.json().get("data") or {}).get("auth_data") or "").strip()
            )
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            raise Xiaov2boardError(
                f"Xiaov2board 登录失败: {_exception_message(exc)}"
            ) from exc
        if not auth_data:
            raise Xiaov2boardError("Xiaov2board 登录响应缺少 auth_data")
        xiaov2board_cache.store_auth_snapshot(cache_key, auth_data)
        return auth_data


def _is_auth_failure(exc: Xiaov2boardError) -> bool:
    cause: BaseException | None = exc
    while cause is not None:
        if (
            isinstance(cause, httpx.HTTPStatusError)
            and cause.response.status_code in {401, 403}
        ):
            return True
        cause = cause.__cause__ or cause.__context__
    return False


def _with_auth_retry(
    client: httpx.Client,
    config: RuntimeConfig,
    operation: Callable[[str], _T],
) -> _T:
    auth_data = _auth(client, config)
    try:
        return operation(auth_data)
    except Xiaov2boardError as exc:
        if not _is_auth_failure(exc):
            raise
        xiaov2board_cache.invalidate_auth(_cache_key(config))
        return operation(_auth(client, config, force_refresh=True))


def _nodes(
    client: httpx.Client, auth_data: str, config: RuntimeConfig
) -> list[dict[str, Any]]:
    try:
        response = client.get(
            f"{config.base_url}/api/v1/{config.admin_path}/server/manage/getNodes",
            headers={"Authorization": auth_data},
        )
        response.raise_for_status()
        data = response.json().get("data") or []
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        raise Xiaov2boardError(
            f"读取 Xiaov2board 节点失败: {_exception_message(exc)}"
        ) from exc
    if not isinstance(data, list):
        raise Xiaov2boardError("Xiaov2board 节点响应格式不正确")
    return [item for item in data if isinstance(item, dict)]


def _node_by_id(
    nodes: list[dict[str, Any]], node_type: str, node_id: int
) -> dict[str, Any] | None:
    return next(
        (
            item
            for item in nodes
            if item.get("type") == node_type and int(item.get("id") or 0) == int(node_id)
        ),
        None,
    )


def _without_generated_keys(value: Any) -> Any:
    """Never expose or send key material that the panel generates and owns."""
    if isinstance(value, dict):
        return {
            key: _without_generated_keys(item)
            for key, item in value.items()
            if "".join(char for char in str(key).lower() if char.isalnum())
            not in _GENERATED_KEY_NAMES
        }
    if isinstance(value, list):
        return [_without_generated_keys(item) for item in value]
    return value


def _public_node(item: dict[str, Any]) -> dict[str, Any]:
    upload = int(item.get("u") or item.get("upload") or 0)
    download = int(item.get("d") or item.get("download") or 0)
    public = {
        "id": item.get("id"),
        "type": item.get("type"),
        "name": item.get("name"),
        "host": item.get("host"),
        "port": item.get("port"),
        "available_status": item.get("available_status"),
        "last_check_at": item.get("last_check_at"),
        "upload_bytes": upload,
        "download_bytes": download,
        "traffic_bytes": upload + download,
        "parent_id": item.get("parent_id"),
        "parent_known": "parent_id" in item,
        "show": item.get("show"),
        "server_port": item.get("server_port"),
        "group_id": item.get("group_id"),
        "tags": item.get("tags"),
        "enabled": bool(item.get("enabled", item.get("show", True))),
    }
    if item.get("type") == "v2node":
        public.update(
            {
                field: _without_generated_keys(item[field])
                for field in V2NODE_FIELDS
                if field in item
            }
        )
    return public


def _editable_payload(node: dict[str, Any], node_id: int) -> dict[str, Any]:
    payload = dict(node)
    for key in (
        "type",
        "online",
        "is_online",
        "last_check_at",
        "last_push_at",
        "available_status",
        "install_command",
        "cache_key",
        "load_status",
        "metrics",
        "u",
        "d",
        "online_conn",
    ):
        payload.pop(key, None)
    payload["id"] = int(node_id)
    return payload


def _save_node(
    client: httpx.Client,
    auth_data: str,
    config: RuntimeConfig,
    node_type: str,
    payload: dict[str, Any],
) -> Any:
    try:
        response = client.post(
            f"{config.base_url}/api/v1/{config.admin_path}/server/{node_type}/save",
            json=payload,
            headers={"Authorization": auth_data},
        )
        response.raise_for_status()
        body = response.json()
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        raise Xiaov2boardError(
            f"保存 Xiaov2board 节点失败: {_exception_message(exc)}"
        ) from exc
    if body.get("data") is not True:
        raise Xiaov2boardError("Xiaov2board 未确认节点保存")
    return body.get("data")


def list_nodes(*, config: RuntimeConfig | None = None) -> list[dict[str, Any]]:
    """Return only non-sensitive node fields for binding UI and diagnostics."""
    config = config or runtime_config()
    cache_key = _cache_key(config)
    ttl_seconds = get_settings().xiaov2board_node_cache_ttl_seconds
    snapshot = xiaov2board_cache.get_node_snapshot(cache_key)
    if snapshot and xiaov2board_cache.is_fresh(snapshot.refreshed_at, ttl_seconds):
        return snapshot.nodes

    with xiaov2board_cache.node_refresh_lock():
        snapshot = xiaov2board_cache.get_node_snapshot(cache_key)
        if snapshot and xiaov2board_cache.is_fresh(snapshot.refreshed_at, ttl_seconds):
            return snapshot.nodes
        with httpx.Client(timeout=12, verify=config.verify_ssl) as client:
            nodes = _with_auth_retry(
                client, config, lambda auth_data: _nodes(client, auth_data, config)
            )
        public_nodes = [
            _public_node(item)
            for item in nodes
            if item.get("id") is not None
            and item.get("type") in SUPPORTED_NODE_TYPES
        ]
        return xiaov2board_cache.store_node_snapshot(
            cache_key, public_nodes
        ).nodes


def list_group_names(config: RuntimeConfig) -> dict[int, str]:
    def fetch(auth_data):
        try:
            response = client.get(
                f"{config.base_url}/api/v1/{config.admin_path}/server/group/fetch",
                headers={"Authorization": auth_data},
            )
            response.raise_for_status()
            rows = response.json().get("data")
        except (httpx.HTTPError, ValueError, AttributeError) as exc:
            raise Xiaov2boardError("读取权限组失败") from exc
        if not isinstance(rows, list):
            raise Xiaov2boardError("权限组响应无效")
        return {int(str(row["id"])): row["name"][:128] for row in rows
                if isinstance(row, dict) and str(row.get("id")).isascii()
                and str(row.get("id")).isdecimal() and len(str(row.get("id"))) <= 18
                and isinstance(row.get("name"), str)}

    with httpx.Client(timeout=12, verify=config.verify_ssl) as client:
        return _with_auth_retry(client, config, fetch)


def get_node_status_from_nodes(
    nodes: list[dict[str, Any]], node_type: str, node_id: int
) -> dict[str, Any]:
    """Read one node status from an already fetched panel snapshot without I/O."""
    node = _node_by_id(nodes, node_type, node_id)
    if node is None:
        raise Xiaov2boardError(f"找不到 Xiaov2board 节点 {node_type}#{node_id}")
    available_status = int(node.get("available_status") or 0)
    return {
        "online": available_status > 0,
        "available_status": available_status,
        "last_check_at": node.get("last_check_at"),
        "name": node.get("name"),
        "host": node.get("host"),
        "port": node.get("port"),
        "upload_bytes": int(
            node.get("u") or node.get("upload") or node.get("upload_bytes") or 0
        ),
        "download_bytes": int(
            node.get("d") or node.get("download") or node.get("download_bytes") or 0
        ),
    }


def get_node_protocol_from_nodes(
    nodes: list[dict[str, Any]], node_type: str, node_id: int
) -> str | None:
    """Read one bound v2node protocol from an already fetched panel snapshot."""
    node = _node_by_id(nodes, node_type, node_id)
    if node is None:
        raise Xiaov2boardError(f"找不到 Xiaov2board 节点 {node_type}#{node_id}")
    if node.get("type") != "v2node":
        return None
    return str(node.get("protocol") or "").strip().lower() or None


def _port_value_like(original: Any, port: int | str) -> int | str:
    if "-" in str(port):
        return str(port)
    return str(port) if isinstance(original, str) else int(port)


def _validate_port_value(port: int | str) -> None:
    text = str(port).strip()
    parts = text.split("-", 1)
    if not all(part.isdigit() for part in parts):
        raise Xiaov2boardError("节点端口必须是 1-65535 的单端口或端口范围")
    values = [int(part) for part in parts]
    if any(value < 1 or value > 65535 for value in values) or (
        len(values) == 2 and values[0] > values[1]
    ):
        raise Xiaov2boardError("节点端口必须是 1-65535 的单端口或端口范围")


def _single_port_number(value: Any, source: str) -> int:
    """Return one listener port as an int, without guessing at malformed input.

    The panel reads port fields back as either strings or numbers, and both are
    genuine compatibility cases, so equality must be judged on the port number.
    Ranges, blanks, booleans and non-digit text are rejected outright instead of
    being coerced, because silently rewriting server_port would move the listener.
    """
    if isinstance(value, bool):
        raise Xiaov2boardError(f"{source} 不是有效的单端口: {value!r}")
    if isinstance(value, int):
        number = value
    elif isinstance(value, str) and value.strip().isdigit():
        number = int(value.strip())
    else:
        raise Xiaov2boardError(f"{source} 不是有效的单端口: {value!r}")
    if not 1 <= number <= 65535:
        raise Xiaov2boardError(f"{source} 必须在 1-65535 之间: {value!r}")
    return number


def sync_node_ip(
    node_type: str, node_id: int, new_ip: str, new_port: int | str | None = None
) -> dict[str, Any]:
    """Fetch the full node and update its client-facing host, plus port when requested."""
    if node_type not in SUPPORTED_NODE_TYPES:
        raise Xiaov2boardError(f"不支持的节点类型: {node_type}")
    config = runtime_config()
    with httpx.Client(timeout=15, verify=config.verify_ssl) as client:
        nodes = _with_auth_retry(
            client, config, lambda auth_data: _nodes(client, auth_data, config)
        )
        node = _node_by_id(nodes, node_type, node_id)
        if node is None:
            raise Xiaov2boardError(f"找不到 Xiaov2board 节点 {node_type}#{node_id}")

        old_ip = node.get("host")
        old_port = node.get("port")
        payload = _editable_payload(node, node_id)
        payload["host"] = new_ip
        if new_port is not None:
            _validate_port_value(new_port)
            # port 是客户端连接端口；server_port 是节点后端监听端口，永不回写后者。
            payload["port"] = _port_value_like(node.get("port"), new_port)
        # save 接口要求 server_port；只能原样回传面板值，不能在 IP/入口切换中改写。
        if payload.get("server_port") != node.get("server_port"):
            raise Xiaov2boardError("内部保护：server_port 必须与面板读回的原值一致")
        _with_auth_retry(
            client,
            config,
            lambda auth_data: _save_node(
                client, auth_data, config, node_type, payload
            ),
        )
        xiaov2board_cache.invalidate_nodes()
        return {
            "id": int(node_id),
            "type": node_type,
            "name": node.get("name"),
            "old_ip": old_ip,
            "new_ip": new_ip,
            "old_port": old_port,
            "new_port": new_port if new_port is not None else old_port,
        }



def set_node_enabled(node_type: str, node_id: int, enabled: bool) -> dict[str, Any]:
    if node_type not in SUPPORTED_NODE_TYPES:
        raise Xiaov2boardError(f"不支持的节点类型: {node_type}")
    config = runtime_config()
    with httpx.Client(timeout=15, verify=config.verify_ssl) as client:
        nodes = _with_auth_retry(
            client, config, lambda auth_data: _nodes(client, auth_data, config)
        )
        node = _node_by_id(nodes, node_type, node_id)
        if node is None:
            raise Xiaov2boardError(f"找不到 Xiaov2board 节点 {node_type}#{node_id}")
        payload = _editable_payload(node, node_id)
        # Laravel 的 v2node save 校验要求 show 命中 0/1，JSON boolean 会被 validation.in 拒绝。
        payload["show"] = int(bool(enabled))
        if "enabled" in node:
            payload["enabled"] = bool(enabled)
        _with_auth_retry(
            client,
            config,
            lambda auth_data: _save_node(
                client, auth_data, config, node_type, payload
            ),
        )
    xiaov2board_cache.invalidate_nodes()
    return {"id": int(node_id), "type": node_type, "enabled": bool(enabled)}


def delete_node(node_type: str, node_id: int) -> dict[str, Any]:
    if node_type not in SUPPORTED_NODE_TYPES:
        raise Xiaov2boardError(f"不支持的节点类型: {node_type}")
    config = runtime_config()
    with httpx.Client(timeout=15, verify=config.verify_ssl) as client:
        def perform(auth_data: str) -> dict[str, Any]:
            try:
                response = client.post(
                    f"{config.base_url}/api/v1/{config.admin_path}/server/{node_type}/drop",
                    json={"id": int(node_id)},
                    headers={"Authorization": auth_data},
                )
                response.raise_for_status()
                body = response.json()
            except (httpx.HTTPError, ValueError, TypeError) as exc:
                raise Xiaov2boardError(
                    f"删除 Xiaov2board 节点失败: {_exception_message(exc)}"
                ) from exc
            if body.get("data") is not True:
                raise Xiaov2boardError("Xiaov2board 未确认节点删除")
            return body

        _with_auth_retry(client, config, perform)
    xiaov2board_cache.invalidate_nodes()
    return {"id": int(node_id), "type": node_type, "deleted": True}
