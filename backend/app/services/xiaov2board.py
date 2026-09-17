"""Xiaov2board admin API adapter for node linkage and unified v2node management."""

from __future__ import annotations

import hashlib
import ipaddress
import re
from copy import deepcopy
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

V2NODE_PROTOCOLS = frozenset(
    {"shadowsocks", "vmess", "vless", "trojan", "tuic", "hysteria2", "anytls"}
)
V2NODE_NETWORKS = frozenset({"tcp", "ws", "grpc", "http", "httpupgrade", "xhttp"})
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
_REALITY_ONLY_TLS_FIELD_NAMES = frozenset(
    {
        "dest",
        "serverport",
        "shortid",
        "shortids",
        "xver",
        "fingerprint",
        "mldsa65seed",
        "mldsa65verify",
    }
)
_CERTIFICATE_ONLY_TLS_FIELD_NAMES = frozenset(
    {"certmode", "allowinsecure", "provider", "dnsenv", "certfile", "keyfile"}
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


def agent_install_config() -> tuple[str, str]:
    """Return the panel URL and decrypted Server Token only for one agent install."""
    config = runtime_config()
    if not config.enabled or not config.base_url.strip():
        raise Xiaov2boardError("Xiaov2board 尚未启用或缺少面板地址")
    if not config.server_token.strip():
        raise Xiaov2boardError("尚未配置 Xiaov2board Server Token")
    return config.base_url.rstrip("/"), config.server_token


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


def _normalized_field_name(value: Any) -> str:
    return "".join(char for char in str(value).lower() if char.isalnum())


def _merge_settings_preserving_generated(
    original: dict[str, Any] | None,
    submitted: dict[str, Any] | None,
) -> dict[str, Any]:
    """Use submitted settings as complete, restoring only panel-owned keys."""
    result = _without_generated_keys(submitted) if isinstance(submitted, dict) else {}

    def restore_generated(source: Any, target: dict[str, Any]) -> bool:
        restored = False
        if not isinstance(source, dict):
            return restored
        for key, value in source.items():
            if _normalized_field_name(key) in _GENERATED_KEY_NAMES:
                # V2nodeController.php save() regenerates REALITY keys when
                # private_key is absent. Only the raw panel value may be echoed.
                target[key] = deepcopy(value)
                restored = True
            elif isinstance(value, dict):
                child = target.get(key)
                child_target = deepcopy(child) if isinstance(child, dict) else {}
                if restore_generated(value, child_target):
                    target[key] = child_target
                    restored = True
        return restored

    restore_generated(original, result)
    return result


def _without_named_fields(
    value: dict[str, Any] | None, names: frozenset[str]
) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    return {
        key: deepcopy(item)
        for key, item in value.items()
        if _normalized_field_name(key) not in names
        and _normalized_field_name(key) not in _GENERATED_KEY_NAMES
    }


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


def _prepare_v2node_payload(
    fields: dict[str, Any], *, require_all: bool
) -> dict[str, Any]:
    unknown = sorted(set(fields) - V2NODE_FIELDS)
    if unknown:
        raise Xiaov2boardError(f"v2node 不支持的字段: {', '.join(unknown)}")
    if require_all:
        missing = sorted(field for field in V2NODE_REQUIRED_FIELDS if fields.get(field) is None)
        if missing:
            raise Xiaov2boardError(f"创建 v2node 缺少必填字段: {', '.join(missing)}")
    if not fields:
        raise Xiaov2boardError("没有可更新的 v2node 字段")

    payload = dict(fields)
    if "group_id" in payload:
        group_ids = payload["group_id"]
        if (
            not isinstance(group_ids, list)
            or not group_ids
            or any(
                isinstance(value, bool) or not isinstance(value, int) or value < 1
                for value in group_ids
            )
        ):
            raise Xiaov2boardError("group_id 必须是非空的正整数数组")
    for field in ("name", "host"):
        if field in payload and (
            not isinstance(payload[field], str) or not payload[field].strip()
        ):
            raise Xiaov2boardError(f"{field} 不能为空")
    if "port" in payload:
        _validate_port_value(payload["port"])
        text = str(payload["port"]).strip()
        payload["port"] = text if "-" in text else int(text)
    if "server_port" in payload:
        payload["server_port"] = _single_port_number(
            payload["server_port"], "server_port"
        )
    if "protocol" in payload and payload["protocol"] not in V2NODE_PROTOCOLS:
        raise Xiaov2boardError("v2node protocol 不受支持")
    if "tls" in payload and payload["tls"] not in {0, 1, 2}:
        raise Xiaov2boardError("tls 必须是 0、1 或 2")
    if "network" in payload and payload["network"] not in V2NODE_NETWORKS:
        raise Xiaov2boardError("v2node network 不受支持")
    for field in ("disable_sni", "zero_rtt_handshake"):
        if field in payload and payload[field] not in {0, 1, False, True}:
            raise Xiaov2boardError(f"{field} 必须是 0 或 1")
        if field in payload:
            payload[field] = int(payload[field])
    if "rate" in payload and (
        isinstance(payload["rate"], bool) or not isinstance(payload["rate"], (int, float))
    ):
        raise Xiaov2boardError("rate 必须是数字")
    for field in ("tls_settings", "network_settings", "encryption_settings"):
        if field in payload and payload[field] is not None:
            if not isinstance(payload[field], dict):
                raise Xiaov2boardError(f"{field} 必须是 JSON 对象")
            sanitized = _without_generated_keys(payload[field])
            if sanitized:
                payload[field] = sanitized
            else:
                payload.pop(field)
    return payload


def list_nodes() -> list[dict[str, Any]]:
    """Return only non-sensitive node fields for binding UI and diagnostics."""
    config = runtime_config()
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


def _validate_protocol_port(protocol: Any, port: Any) -> None:
    _validate_port_value(port)
    if "-" in str(port) and str(protocol or "").strip().lower() not in {
        "hysteria2",
        "tuic",
    }:
        raise Xiaov2boardError("客户端端口范围只允许用于 hysteria2 或 tuic")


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


def create_node(
    *,
    group_id: list[int],
    name: str,
    host: str,
    port: int | str,
    server_port: int,
    protocol: str,
    tls: int,
    disable_sni: int,
    zero_rtt_handshake: int,
    rate: int | float,
    network: str | None = None,
    **optional_fields: Any,
) -> dict[str, Any]:
    """Create one unified v2node; legacy per-protocol tables are intentionally unsupported."""
    # Xiaov2board's unified save validator requires network for every protocol,
    # although v2node ignores it for the native QUIC protocols.
    panel_network = network or (
        "tcp" if protocol in {"hysteria2", "tuic"} else None
    )
    payload = _prepare_v2node_payload(
        {
            "group_id": group_id,
            "name": name,
            "host": host,
            "port": port,
            "server_port": server_port,
            "protocol": protocol,
            "tls": tls,
            "network": panel_network,
            "disable_sni": disable_sni,
            "zero_rtt_handshake": zero_rtt_handshake,
            "rate": rate,
            **{key: value for key, value in optional_fields.items() if value is not None},
        },
        require_all=True,
    )
    _validate_protocol_port(payload.get("protocol"), payload.get("port"))
    config = runtime_config()
    with httpx.Client(timeout=15, verify=config.verify_ssl) as client:
        _with_auth_retry(
            client,
            config,
            lambda auth_data: _save_node(
                client, auth_data, config, "v2node", payload
            ),
        )
    xiaov2board_cache.invalidate_nodes()
    return {"created": True, "type": "v2node", "name": name}


def _template_tags(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(tag).strip() for tag in value if str(tag).strip()]
    if isinstance(value, str):
        return [tag.strip() for tag in value.split(",") if tag.strip()]
    return []


PROTOCOL_FIELD_MATRIX: dict[str, dict[str, Any]] = {
    "shadowsocks": {
        "required": ("cipher",),
        "networks": ("tcp", "http"),
        "special": ("cipher",),
        "tls": (0,),
    },
    "vmess": {
        "required": ("network",),
        "networks": ("tcp", "ws", "grpc", "httpupgrade", "xhttp"),
        "special": (),
        "tls": (0, 1),
    },
    "vless": {
        "required": ("network",),
        "networks": ("tcp", "ws", "grpc", "httpupgrade", "xhttp"),
        "special": ("flow", "encryption", "encryption_settings"),
        "tls": (0, 1, 2),
    },
    "trojan": {
        "required": ("network",),
        "networks": ("tcp", "ws", "grpc"),
        "special": (),
        "tls": (1,),
    },
    "tuic": {
        "required": (),
        "networks": (),
        "special": ("udp_relay_mode", "congestion_control"),
        "tls": (1,),
    },
    "hysteria2": {
        "required": ("up_mbps", "down_mbps"),
        "networks": (),
        "special": ("up_mbps", "down_mbps", "obfs", "obfs_password"),
        "tls": (1,),
    },
    "anytls": {
        "required": ("network",),
        "networks": ("tcp", "ws", "grpc", "httpupgrade", "xhttp"),
        "special": ("padding_scheme",),
        "tls": (1, 2),
    },
}

NODE_FORM_SECTIONS = (
    {"key": "basic", "label": "1. 基础"},
    {"key": "security", "label": "2. 安全与证书"},
    {"key": "transport", "label": "3. 传输"},
    {"key": "protocol", "label": "4. 协议特有"},
    {"key": "advanced", "label": "5. 高级"},
)

_NODE_FORM_COMMON_FIELDS: dict[str, dict[str, Any]] = {
    "group_id": {"section": "basic", "state": "required"},
    "name": {"section": "basic", "state": "required"},
    "host": {"section": "basic", "state": "required", "template_state": "optional"},
    "port": {"section": "basic", "state": "required", "default": 443},
    "server_port": {"section": "basic", "state": "required", "default": 443},
    "protocol": {"section": "basic", "state": "required"},
    "rate": {"section": "basic", "state": "required", "default": 1},
    "listen_ip": {"section": "advanced", "state": "optional", "default": "0.0.0.0"},
    "route_id": {"section": "advanced", "state": "optional"},
    "parent_id": {"section": "advanced", "state": "optional"},
    "sort": {"section": "advanced", "state": "optional", "default": 0},
    "tags": {"section": "advanced", "state": "optional"},
    "show": {"section": "advanced", "state": "optional", "default": 1},
}

_NODE_FORM_SECURITY_RULES: dict[str, Any] = {
    "0": {"fields": {}},
    "1": {
        "fields": {
            "cert_mode": {
                "section": "security",
                "state": "required",
                "options": ["self", "http", "dns"],
                "default": "self",
                "json_field": "tls_settings",
                "json_path": ["cert_mode"],
            }
        },
        "variants": {
            "self": {
                "allow_insecure": {
                    "section": "security",
                    "state": "fixed",
                    "value": "1",
                    "json_field": "tls_settings",
                    "json_path": ["allow_insecure"],
                }
            },
            "http": {
                "server_name": {
                    "section": "security",
                    "state": "required",
                    "template_state": "optional",
                    "json_field": "tls_settings",
                    "json_path": ["server_name"],
                }
            },
            "dns": {
                "server_name": {
                    "section": "security",
                    "state": "required",
                    "template_state": "optional",
                    "json_field": "tls_settings",
                    "json_path": ["server_name"],
                },
                "provider": {
                    "section": "security", "state": "required",
                    "json_field": "tls_settings", "json_path": ["provider"],
                },
                "dns_env": {
                    "section": "security", "state": "required",
                    "json_field": "tls_settings", "json_path": ["dns_env"],
                },
            },
        },
    },
    "2": {
        "fields": {
            "dest": {
                "section": "security",
                "state": "required",
                "template_state": "optional",
                "json_field": "tls_settings",
                "json_path": ["dest"],
            },
            "server_name": {
                "section": "security",
                "state": "required",
                "template_state": "optional",
                "json_field": "tls_settings",
                "json_path": ["server_name"],
            },
            "short_id": {
                "section": "security",
                "state": "optional",
                "json_field": "tls_settings",
                "json_path": ["short_id"],
            },
            "fingerprint": {
                "section": "security",
                "state": "optional",
                "json_field": "tls_settings",
                "json_path": ["fingerprint"],
                "options": [
                    "chrome", "firefox", "safari", "ios", "android", "edge",
                    "360", "qq", "random", "randomized",
                ],
            },
        }
    },
}

_NODE_FORM_TRANSPORT_RULES: dict[str, Any] = {
    "tcp": {},
    "ws": {
        "transport_path": {
            "section": "transport", "state": "optional", "default": "/",
            "json_field": "network_settings", "json_path": ["path"],
        },
    },
    "grpc": {
        "transport_service_name": {
            "section": "transport", "state": "required",
            "json_field": "network_settings", "json_path": ["service_name"],
        },
    },
    "http": {
        "transport_path": {
            "section": "transport", "state": "optional", "default": "/",
            "json_field": "network_settings", "json_path": ["path"],
        },
    },
    "httpupgrade": {
        "transport_path": {
            "section": "transport", "state": "optional", "default": "/",
            "json_field": "network_settings", "json_path": ["path"],
        },
    },
    "xhttp": {
        "transport_mode": {
            "section": "transport", "state": "required", "default": "auto",
            "options": ["auto", "packet-up"],
            "json_field": "network_settings", "json_path": ["mode"],
        },
        "transport_path": {
            "section": "transport", "state": "optional",
            "json_field": "network_settings", "json_path": ["path"],
        },
        "transport_host": {
            "section": "transport", "state": "optional",
            "json_field": "network_settings", "json_path": ["host"],
        },
    },
}


def v2node_form_capability_catalog() -> dict[str, Any]:
    """Build the UI capability catalog directly from the validated protocol matrix."""
    protocols: dict[str, dict[str, Any]] = {}
    for protocol, rule in PROTOCOL_FIELD_MATRIX.items():
        protocol_fields: dict[str, dict[str, Any]] = {}
        for field in rule["special"]:
            protocol_fields[field] = {
                "section": "protocol",
                "state": "required" if field in rule["required"] else "optional",
            }
        if protocol == "hysteria2":
            protocol_fields["obfs_password"]["requires"] = "obfs"
            protocol_fields["obfs_password"]["state"] = "required"
        if protocol == "vless":
            protocol_fields["flow"]["when"] = {"network": "tcp"}
            protocol_fields["trusted_x_forwarded_for"] = {
                "section": "advanced",
                "state": "required",
                "when": {"listen_ip": "127.0.0.1"},
                "must_include": "X-V2Node-Proxy",
            }
        if protocol == "tuic":
            protocol_fields.update(
                {
                    "disable_sni": {"section": "protocol", "state": "optional"},
                    "zero_rtt_handshake": {
                        "section": "protocol",
                        "state": "optional",
                    },
                }
            )
        tls_modes = list(rule["tls"])
        networks = list(rule["networks"])
        protocols[protocol] = {
            "tls_modes": tls_modes,
            "networks": networks,
            "required": list(rule["required"]),
            "special": list(rule["special"]),
            "protocol_fields": protocol_fields,
            "fixed_listen_ip": (
                "0.0.0.0" if protocol in {"hysteria2", "tuic"} else None
            ),
            "json_fields": [
                field
                for field, applicable in (
                    ("tls_settings", any(mode > 0 for mode in tls_modes)),
                    ("network_settings", bool(networks)),
                    ("encryption_settings", protocol == "vless"),
                    ("padding_scheme", protocol == "anytls"),
                )
                if applicable
            ],
            "reality_sni_library": protocol == "vless",
            "allows_port_range": protocol in {"hysteria2", "tuic"},
            # The panel's /save schema still requires network for every v2node.
            # QUIC protocols do not consume it, so the form hides it and sends
            # this compatibility placeholder instead.
            "submit_defaults": ({"network": "tcp"} if not networks else {}),
        }
    return {
        "version": 1,
        "default_protocol": "vless",
        "sections": [dict(section) for section in NODE_FORM_SECTIONS],
        "common_fields": {
            field: dict(definition)
            for field, definition in _NODE_FORM_COMMON_FIELDS.items()
        },
        "security_rules": _without_generated_keys(_NODE_FORM_SECURITY_RULES),
        "transport_rules": _without_generated_keys(_NODE_FORM_TRANSPORT_RULES),
        "compatibility_defaults": {
            "disable_sni": 0,
            "zero_rtt_handshake": 0,
        },
        "nested_validation_sections": {
            "tls_settings": "security",
            "network_settings": "transport",
            "encryption_settings": "protocol",
            "padding_scheme": "protocol",
        },
        "protocols": protocols,
    }

_PROTOCOL_SPECIAL_FIELDS = frozenset(
    {
        "flow",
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
    }
)


# 面板 /save 会给每一行 v2node 补上这些列，即使提交时根本没带它们。
# 实测 2026-09-15：不提交 up_mbps/down_mbps 建 anytls 节点（#32、#35），读回都是 0。
# 把面板自己补的默认值报成「协议不适用」，会让配置正确的节点长期显示警告。
_PANEL_INJECTED_DEFAULTS: dict[str, frozenset[int]] = {
    "up_mbps": frozenset({0}),
    "down_mbps": frozenset({0}),
}
# hysteria2 / tuic 的 network 是保存接口的兼容占位（见 AGENTS.md 字段矩阵），
# 只有占位值不报；其它取值说明是从别的协议复制过来没清理，仍然要报。
_PANEL_PLACEHOLDER_NETWORK = "tcp"


def _is_panel_injected_default(field: str, value: Any) -> bool:
    allowed = _PANEL_INJECTED_DEFAULTS.get(field)
    if allowed is None or isinstance(value, bool):
        return False
    if isinstance(value, str):
        text = value.strip()
        if not text.isdigit():
            return False
        value = int(text)
    return value in allowed


def _is_configured_value(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, dict, tuple, set)):
        return bool(value)
    return True


def _config_issue(
    code: str,
    field: str,
    message: str,
    fix: str,
    *,
    severity: str = "error",
) -> dict[str, str]:
    return {
        "code": code,
        "field": field,
        "severity": severity,
        "message": message,
        "fix": fix,
    }


def _host_is_ip(host: Any) -> bool:
    text = str(host or "").strip().strip("[]")
    if not text:
        return False
    try:
        ipaddress.ip_address(text)
    except ValueError:
        return False
    return True


def _trusted_forwarded_for(node: dict[str, Any]) -> Any:
    trusted = node.get("trusted_x_forwarded_for")
    network_settings = node.get("network_settings")
    if not _is_configured_value(trusted) and isinstance(network_settings, dict):
        trusted = network_settings.get("trusted_x_forwarded_for")
    return trusted


def _port_intervals(value: Any) -> list[tuple[int, int]]:
    intervals: list[tuple[int, int]] = []
    for part in str(value or "").split(","):
        text = part.strip()
        if not text:
            continue
        bounds = text.split("-", 1)
        if not all(bound.strip().isdigit() for bound in bounds):
            continue
        start = int(bounds[0])
        end = int(bounds[-1])
        if 1 <= start <= end <= 65535:
            intervals.append((start, end))
    return intervals


def _protocol_config_issues(
    node: dict[str, Any], *, template_mode: bool = False
) -> list[dict[str, str]]:
    """Check fields actually consumed by v2node, apart from panel-wide fields."""
    protocol = str(node.get("protocol") or "").strip().lower()
    rule = PROTOCOL_FIELD_MATRIX.get(protocol)
    if rule is None:
        return [
            _config_issue(
                "unsupported_protocol",
                "protocol",
                f"协议 {protocol or '(空)'} 不在 v2node 的七种协议定义中。",
                "请改为 shadowsocks、vmess、vless、trojan、tuic、hysteria2 或 anytls。",
            )
        ]

    issues: list[dict[str, str]] = []
    for field in rule["required"]:
        if not _is_configured_value(node.get(field)):
            issues.append(
                _config_issue(
                    "missing_required_field",
                    field,
                    f"{protocol} 缺少必填字段 {field}。",
                    f"请在面板节点配置中填写 {field} 后重新保存。",
                )
            )

    try:
        tls = int(node.get("tls"))
    except (TypeError, ValueError):
        tls = -1
    if tls not in rule["tls"]:
        expected = "/".join(str(value) for value in rule["tls"])
        issues.append(
            _config_issue(
                "invalid_tls_mode",
                "tls",
                f"{protocol} 的 tls={node.get('tls')!r} 不符合协议定义。",
                f"请把 tls 改为 {expected}。",
            )
        )

    networks = rule["networks"]
    network = str(node.get("network") or "").strip().lower()
    if not networks:
        if (
            _is_configured_value(node.get("network"))
            and network != _PANEL_PLACEHOLDER_NETWORK
        ):
            issues.append(
                _config_issue(
                    "field_not_applicable",
                    "network",
                    f"{protocol} 不使用 network；它有自己的 QUIC 传输。",
                    "请在 NodeKeeper 表单中保持未设置；面板 /save 若强制保存 tcp，它仅是兼容占位，不会被 v2node 使用。",
                    severity="warning",
                )
            )
        if _is_configured_value(node.get("network_settings")):
            issues.append(
                _config_issue(
                    "field_not_applicable",
                    "network_settings",
                    f"{protocol} 不读取 network_settings。",
                    "请清空 network_settings，避免把无效配置误认为实际传输参数。",
                    severity="warning",
                )
            )
    elif network and network not in networks:
        issues.append(
            _config_issue(
                "invalid_network",
                "network",
                f"{protocol} 不支持 network={network}。",
                f"请选择以下传输之一：{', '.join(networks)}。",
            )
        )
    elif network in {"ws", "grpc", "httpupgrade", "xhttp", "http"}:
        settings = node.get("network_settings")
        if not isinstance(settings, dict) or not settings:
            issues.append(
                _config_issue(
                    "missing_network_settings",
                    "network_settings",
                    f"{protocol} 使用 {network}，但缺少 network_settings。",
                    "请填写该传输的路径/Host、serviceName 或 mode 等面板所需参数。",
                )
            )

    applicable_special = set(rule["special"])
    for field in sorted(_PROTOCOL_SPECIAL_FIELDS - applicable_special):
        value = node.get(field)
        if _is_configured_value(value) and not _is_panel_injected_default(field, value):
            issues.append(
                _config_issue(
                    "field_not_applicable",
                    field,
                    f"字段 {field} 不属于 {protocol} 协议。",
                    f"请从该节点配置中清空 {field}；v2node 不会为 {protocol} 使用它。",
                    severity="warning",
                )
            )

    if protocol == "vless" and _is_configured_value(node.get("flow")) and network != "tcp":
        issues.append(
            _config_issue(
                "flow_requires_tcp",
                "flow",
                "VLESS flow 只应在 TCP + XTLS Vision 档使用。",
                "请清空 flow，或把 network 改为 tcp 并使用 xtls-rprx-vision。",
            )
        )
    if protocol == "hysteria2" and _is_configured_value(node.get("obfs")) and not _is_configured_value(node.get("obfs_password")):
        issues.append(
            _config_issue(
                "missing_obfs_password",
                "obfs_password",
                "Hysteria2 已启用 obfs，但缺少 obfs_password。",
                "请填写 obfs_password，或关闭 obfs。",
            )
        )

    if tls == 1 and protocol != "shadowsocks":
        tls_settings = node.get("tls_settings")
        if not isinstance(tls_settings, dict):
            tls_settings = {}
        cert_mode = str(tls_settings.get("cert_mode") or "").strip().lower()
        if cert_mode not in {"self", "http", "dns"}:
            issues.append(
                _config_issue(
                    "missing_cert_mode",
                    "tls_settings.cert_mode",
                    f"{protocol} 使用 TLS，需要 tls_settings.cert_mode=self/http/dns。",
                    "请在 tls_settings.cert_mode 中选择 self、http 或 dns。",
                )
            )
        elif cert_mode == "self":
            if str(tls_settings.get("allow_insecure") or "0") != "1":
                issues.append(
                    _config_issue(
                        "self_cert_requires_allow_insecure",
                        "tls_settings.allow_insecure",
                        "自签证书无法通过客户端的公共 CA 校验，但 allow_insecure 不是 1。",
                        '请把 tls_settings.allow_insecure 设为字符串 "1"，并确认客户端允许不安全证书。',
                    )
                )
        else:
            if not template_mode and _host_is_ip(node.get("host")):
                issues.append(
                    _config_issue(
                        "acme_requires_domain_host",
                        "host",
                        f"cert_mode={cert_mode} 不能以裸 IP 作为节点 host。",
                        "请把 host 改为已解析到该实例公网 IP 的域名，再申请证书。",
                    )
                )
            if (
                not template_mode
                and not _is_configured_value(tls_settings.get("server_name"))
            ):
                issues.append(
                    _config_issue(
                        "missing_server_name",
                        "tls_settings.server_name",
                        f"cert_mode={cert_mode} 缺少证书域名 server_name。",
                        "请填写已解析到该实例的证书域名。",
                    )
                )
            if cert_mode == "dns":
                for field in ("provider", "dns_env"):
                    if not _is_configured_value(tls_settings.get(field)):
                        issues.append(
                            _config_issue(
                                "missing_dns_certificate_field",
                                f"tls_settings.{field}",
                                f"DNS-01 证书模式缺少 {field}。",
                                f"请在面板 TLS 设置中填写 {field}。",
                            )
                        )

        reality_only_fields = (
            "dest",
            "server_port",
            "short_id",
            "short_ids",
            "xver",
            "private_key",
            "public_key",
            "mldsa65Seed",
        )
        leftovers = [
            field
            for field in reality_only_fields
            if _is_configured_value(tls_settings.get(field))
        ]
        if leftovers:
            issues.append(
                _config_issue(
                    "tls_settings_mode_mismatch",
                    "tls_settings",
                    "TLS=1 的真实证书配置残留了 REALITY 专用字段："
                    + ", ".join(leftovers)
                    + "。",
                    "请保留 cert_mode/server_name/证书申请字段，并清除上述 REALITY 字段后重新保存。",
                    severity="warning",
                )
            )

    if tls == 2 and protocol in {"vless", "anytls"}:
        tls_settings = node.get("tls_settings")
        if not isinstance(tls_settings, dict):
            tls_settings = {}
        if (
            template_mode
            and protocol == "vless"
            and (
                _is_configured_value(tls_settings.get("dest"))
                or _is_configured_value(tls_settings.get("server_name"))
            )
        ):
            issues.append(
                _config_issue(
                    "template_fixed_reality_sni",
                    "tls_settings.server_name",
                    "模板写死了 REALITY SNI（dest/server_name），同一个 SNI 只能绑定一个节点。",
                    "开通实例时会以所选 SNI 覆盖；请在节点管理中编辑该模板并重新保存以清除。",
                    severity="warning",
                )
            )
        if (
            not template_mode
            and not _is_configured_value(tls_settings.get("server_name"))
        ):
            issues.append(
                _config_issue(
                    "missing_reality_server_name",
                    "tls_settings.server_name",
                    "REALITY 缺少 tls_settings.server_name。",
                    "请人工填写与伪装目标一致的单数 server_name；程序不会生成域名。",
                )
            )

    trusted = _trusted_forwarded_for(node)
    if _is_configured_value(trusted) and node.get("listen_ip") != "127.0.0.1":
        issues.append(
            _config_issue(
                "direct_node_trusts_forwarded_for",
                "trusted_x_forwarded_for",
                "直连节点前面没有可信反代，却配置了 trusted_x_forwarded_for。",
                "请清空 trusted_x_forwarded_for；只有监听 127.0.0.1、由本机反代转发时才应设置。",
                severity="warning",
            )
        )

    if node.get("listen_ip") == "127.0.0.1" and protocol in {"hysteria2", "tuic"}:
        issues.append(
            _config_issue(
                "quic_loopback_listener",
                "listen_ip",
                f"{protocol} 使用 QUIC，却只监听 127.0.0.1，公网客户端无法连接；HTTP Nginx 掩护档不适用于该协议。",
                "请把 listen_ip 改为 0.0.0.0，并确认对应 UDP 端口已放行。",
                severity="error",
            )
        )

    if node.get("listen_ip") == "127.0.0.1" and protocol == "vless":
        trusted = _trusted_forwarded_for(node)
        if not isinstance(trusted, list) or "X-V2Node-Proxy" not in trusted:
            issues.append(
                _config_issue(
                    "nginx_cover_requires_trusted_proxy",
                    "trusted_x_forwarded_for",
                    "Nginx 掩护档必须信任本机反代标记 X-V2Node-Proxy。",
                    "请把 trusted_x_forwarded_for 设为包含 X-V2Node-Proxy 的数组。",
                )
            )

    client_port = str(node.get("port") or "")
    server_port = str(node.get("server_port") or "")
    if "-" in client_port or "," in client_port:
        client_intervals = _port_intervals(client_port)
        server_intervals = _port_intervals(server_port)
        overlaps = any(
            max(client_start, server_start) <= min(client_end, server_end)
            for client_start, client_end in client_intervals
            for server_start, server_end in server_intervals
        )
        # Hysteria's own port-hopping guide redirects 20000:50000 to a 443 listener:
        # the range need not include the listener, it only needs UDP NAT to reach it.
        without_nat = (
            "否则只有恰好命中监听端口的连接可用"
            if overlaps
            else "否则所有连接都会失败"
        )
        issues.append(
            _config_issue(
                "port_hopping_nat_required",
                "port",
                f"客户端端口 {client_port} 是跳跃范围，服务端监听 {server_port}；范围不需要包含监听端口。",
                "由 NodeKeeper 开通并自动部署的实例已自动下发持久化 UDP NAT，无需处理；"
                f"手工搭建或外部节点仍需自行把 UDP {client_port} 转发到 {server_port}，"
                f"{without_nat}。",
                severity="warning",
            )
        )
    return issues


def inspect_v2node_config(
    node: dict[str, Any], *, template_mode: bool = False
) -> dict[str, Any]:
    """Return a read-only, actionable health report for one unified v2node."""
    issues: list[dict[str, str]] = []
    panel_fields = (
        "group_id",
        "name",
        "host",
        "port",
        "server_port",
        "protocol",
        "tls",
        "disable_sni",
        "zero_rtt_handshake",
        "rate",
    )
    for field in panel_fields:
        if template_mode and field == "host":
            continue
        if not _is_configured_value(node.get(field)):
            issues.append(
                _config_issue(
                    "missing_panel_field",
                    field,
                    f"面板节点缺少必填字段 {field}。",
                    f"请在面板中补填 {field} 并重新保存节点。",
                )
            )
    issues.extend(_protocol_config_issues(node, template_mode=template_mode))
    has_errors = any(issue["severity"] == "error" for issue in issues)
    return {
        "ok": not issues,
        "has_errors": has_errors,
        "status": "error" if has_errors else "healthy" if not issues else "warning",
        "issues": issues,
    }


TEMPLATE_PLACEHOLDER_HOST = "0.0.0.0"


def is_template_node(node: dict[str, Any]) -> bool:
    return "template" in _template_tags(node.get("tags")) and not bool(
        node.get("show", 0)
    )


def template_requirements(node: dict[str, Any]) -> dict[str, Any]:
    tls = int(node.get("tls") or 0)
    protocol = str(node.get("protocol") or "").strip().lower()
    tls_settings = node.get("tls_settings")
    if not isinstance(tls_settings, dict):
        tls_settings = {}
    cert_mode = str(tls_settings.get("cert_mode") or "").strip().lower() or None
    fixed_reality_sni = bool(
        protocol == "vless"
        and tls == 2
        and (tls_settings.get("dest") or tls_settings.get("server_name"))
    )
    return {
        "cert_mode": cert_mode,
        "needs_domain": tls == 1 and cert_mode in {"http", "dns"},
        # A REALITY template never pins an SNI: one SNI binds one node, so every
        # launch selects from the library and overrides any leftover value.
        "needs_reality_sni": protocol == "vless" and tls == 2,
        "has_fixed_reality_sni": fixed_reality_sni,
    }


def _without_stale_forwarded_for(payload: dict[str, Any]) -> dict[str, Any]:
    """Drop trusted_x_forwarded_for unless the node actually sits behind a
    local reverse proxy (listen_ip=127.0.0.1). Copied verbatim from a template
    or an older config, it otherwise survives protocol/listen_ip switches and
    reappears on nodes that have no proxy in front of them to set it."""
    if payload.get("listen_ip") != "127.0.0.1" and "trusted_x_forwarded_for" in payload:
        payload = dict(payload)
        payload.pop("trusted_x_forwarded_for", None)
    return payload


def _template_fields(fields: dict[str, Any]) -> dict[str, Any]:
    payload = dict(fields)
    payload["host"] = TEMPLATE_PLACEHOLDER_HOST
    payload["show"] = 0
    tags = _template_tags(payload.get("tags"))
    payload["tags"] = [*tags, "template"] if "template" not in tags else tags
    payload = _without_stale_forwarded_for(payload)
    tls_settings = payload.get("tls_settings")
    if isinstance(tls_settings, dict):
        tls_settings = dict(tls_settings)
        # Templates contain preferences, never a machine-specific domain, SNI or short_id.
        tls_settings.pop("server_name", None)
        if payload.get("tls") in {2, "2"}:
            tls_settings.pop("dest", None)
            tls_settings.pop("short_id", None)
        payload["tls_settings"] = tls_settings
    return payload


def create_template(**fields: Any) -> dict[str, Any]:
    """Save a template through the normal full-field v2node creation path."""
    return create_node(**_template_fields(fields))


def update_template(template_id: int, **fields: Any) -> dict[str, Any]:
    """Update a template through the normal full-field merge/save path."""
    return update_node(template_id, **_template_fields(fields))


def get_template_launch_context(
    template_id: int, *, require_auto_deployable: bool = False
) -> dict[str, Any]:
    config = runtime_config()
    with httpx.Client(timeout=15, verify=config.verify_ssl) as client:
        nodes = _with_auth_retry(
            client, config, lambda auth_data: _nodes(client, auth_data, config)
        )
        template = _checked_template(nodes, template_id)
    health = inspect_v2node_config(template, template_mode=True)
    errors = [issue for issue in health["issues"] if issue["severity"] == "error"]
    if errors:
        raise Xiaov2boardError(
            f"模板 #{template_id} 配置体检未通过: {errors[0]['message']} {errors[0]['fix']}"
        )
    profile = (
        validate_auto_deploy_template(template, template_mode=True)
        if require_auto_deployable
        else None
    )
    return {
        "requirements": template_requirements(template),
        "health": health,
        "profile": profile,
    }


def validate_reality_direct_auto_deploy_template(node: dict[str, Any]) -> str:
    """Validate and identify one of the three supported direct REALITY profiles."""
    network_settings = node.get("network_settings")
    if node.get("protocol") != "vless":
        raise Xiaov2boardError("自动部署只支持 protocol=vless 的 REALITY 模板")
    if node.get("tls") not in {2, "2"}:
        raise Xiaov2boardError("自动部署要求模板 tls=2（REALITY）")
    if node.get("listen_ip") == "127.0.0.1":
        raise Xiaov2boardError(
            "该档位需要机器上有 Nginx 反代，尚未支持自动部署"
        )
    if node.get("listen_ip") != "0.0.0.0":
        raise Xiaov2boardError("REALITY 直连模板必须设置 listen_ip=0.0.0.0")
    if node.get("port") not in {443, "443"}:
        raise Xiaov2boardError("REALITY 直连模板的客户端连接端口 port 必须是 443")
    if node.get("server_port") not in {443, "443"}:
        raise Xiaov2boardError("REALITY 直连模板的后端监听端口 server_port 必须是 443")

    network = node.get("network")
    flow = str(node.get("flow") or "").strip()
    if network == "xhttp":
        if flow:
            raise Xiaov2boardError("XHTTP+REALITY 模板不能设置 flow")
        if not isinstance(network_settings, dict):
            raise Xiaov2boardError("XHTTP+REALITY 模板必须设置 network_settings.mode")
        mode = network_settings.get("mode")
        if mode not in {"auto", "packet-up"}:
            raise Xiaov2boardError(
                "XHTTP+REALITY 模板的 network_settings.mode 必须是 auto 或 packet-up"
            )
        return f"xhttp-{mode}"

    if network == "tcp":
        if flow != "xtls-rprx-vision":
            raise Xiaov2boardError(
                "TCP+REALITY 模板必须设置 flow=xtls-rprx-vision"
            )
        header = network_settings.get("header") if isinstance(network_settings, dict) else None
        if not isinstance(header, dict) or header.get("type") != "none":
            raise Xiaov2boardError(
                "TCP+REALITY+Vision 模板必须设置 network_settings.header.type=none"
            )
        return "tcp-vision"

    raise Xiaov2boardError("自动部署只支持 XHTTP 或 TCP+Vision 的 REALITY 直连模板")


def validate_nginx_cover_auto_deploy_template(node: dict[str, Any]) -> dict[str, Any]:
    """Validate the TLS/XHTTP loopback profile used behind the local Nginx cover."""
    if node.get("protocol") != "vless":
        raise Xiaov2boardError("Nginx 掩护模板必须设置 protocol=vless")
    if node.get("tls") not in {1, "1"}:
        raise Xiaov2boardError("Nginx 掩护模板必须设置 tls=1（真实证书）")
    if node.get("listen_ip") != "127.0.0.1":
        raise Xiaov2boardError("Nginx 掩护模板必须设置 listen_ip=127.0.0.1")
    if node.get("port") not in {443, "443"}:
        raise Xiaov2boardError("Nginx 掩护模板的客户端连接端口 port 必须是 443")
    if node.get("server_port") not in {443, "443"}:
        raise Xiaov2boardError("Nginx 掩护模板的后端监听端口 server_port 必须是 443")
    if node.get("network") != "xhttp":
        raise Xiaov2boardError("Nginx 掩护模板必须设置 network=xhttp")
    network_settings = node.get("network_settings")
    if not isinstance(network_settings, dict):
        raise Xiaov2boardError("Nginx 掩护模板缺少 network_settings")
    if network_settings.get("mode") != "packet-up":
        raise Xiaov2boardError("Nginx 掩护模板必须设置 network_settings.mode=packet-up")
    path = str(network_settings.get("path") or "").strip()
    if (
        path == "/"
        or not re.fullmatch(r"/[A-Za-z0-9._~/-]+", path)
        or "//" in path
        or any(part in {".", ".."} for part in path.split("/"))
    ):
        raise Xiaov2boardError(
            "Nginx 掩护模板的 network_settings.path 必须是非根、安全路径"
        )
    trusted = _trusted_forwarded_for(node)
    if not isinstance(trusted, list) or "X-V2Node-Proxy" not in trusted:
        raise Xiaov2boardError(
            "Nginx 掩护模板的 trusted_x_forwarded_for 必须包含 X-V2Node-Proxy"
        )
    tls_settings = node.get("tls_settings")
    if not isinstance(tls_settings, dict):
        raise Xiaov2boardError("Nginx 掩护模板缺少 tls_settings")
    cert_mode = str(tls_settings.get("cert_mode") or "").strip().lower()
    if cert_mode not in {"dns", "http"}:
        raise Xiaov2boardError("Nginx 掩护模板的 tls_settings.cert_mode 必须是 dns 或 http")
    return {
        "profile": "nginx-cover",
        "cert_mode": cert_mode,
        "xhttp_path": path,
        "cert_file": str(tls_settings.get("cert_file") or "").strip() or None,
        "key_file": str(tls_settings.get("key_file") or "").strip() or None,
    }


def validate_generic_direct_auto_deploy_template(
    node: dict[str, Any], *, template_mode: bool = False
) -> dict[str, Any]:
    """Validate a direct v2node profile whose listener is managed by the panel."""
    protocol = str(node.get("protocol") or "").strip().lower()
    if protocol == "ssr":
        raise Xiaov2boardError(
            "ssr 不在 v2node 协议表内，不支持自动部署"
        )
    if protocol not in V2NODE_PROTOCOLS:
        raise Xiaov2boardError(
            "通用直连自动部署只支持 shadowsocks、vmess、vless、trojan、"
            "tuic、hysteria2、anytls"
        )
    if node.get("listen_ip") != "0.0.0.0":
        raise Xiaov2boardError("通用直连模板必须设置 listen_ip=0.0.0.0")

    blocking_issues = [
        issue
        for issue in _protocol_config_issues(node, template_mode=template_mode)
        if issue["severity"] == "error"
    ]
    if blocking_issues:
        issue = blocking_issues[0]
        raise Xiaov2boardError(f"{issue['message']} {issue['fix']}")

    try:
        listen_port = int(node.get("server_port"))
    except (TypeError, ValueError) as exc:
        raise Xiaov2boardError(
            "通用直连模板缺少有效的后端监听端口 server_port"
        ) from exc
    if not 1 <= listen_port <= 65535:
        raise Xiaov2boardError(
            "通用直连模板的后端监听端口 server_port 必须在 1-65535 之间"
        )

    tls = node.get("tls")
    if tls not in {0, "0", 1, "1"}:
        raise Xiaov2boardError("通用直连模板的 tls 必须是 0 或 1")
    requires_cert = protocol in {"hysteria2", "tuic", "anytls"} or (
        tls in {1, "1"} and protocol in {"vmess", "vless", "trojan"}
    )
    cert_mode: str | None = None
    if requires_cert:
        tls_settings = node.get("tls_settings")
        if not isinstance(tls_settings, dict):
            raise Xiaov2boardError(
                f"{protocol} 通用直连模板需要 tls_settings.cert_mode"
            )
        cert_mode = str(tls_settings.get("cert_mode") or "").strip().lower()
        if cert_mode not in {"self", "http", "dns"}:
            raise Xiaov2boardError(
                f"{protocol} 通用直连模板的 tls_settings.cert_mode "
                "必须是 self、http 或 dns"
            )

    transport = "udp" if protocol in {"hysteria2", "tuic"} else "tcp"
    client_port = str(node.get("port") or "").strip()
    # A client-facing range means port hopping: the listener still binds one port,
    # so the machine needs a NAT rule covering the whole range.
    hopping_intervals = [
        interval
        for interval in _port_intervals(client_port)
        if interval[0] != interval[1]
    ]
    if hopping_intervals and transport != "udp":
        raise Xiaov2boardError(
            "端口跳跃只适用于 hysteria2 / tuic 等 UDP 协议"
        )
    return {
        "profile": "direct-generic",
        "listen_port": listen_port,
        "transport": transport,
        "cert_mode": cert_mode,
        "client_port": client_port,
        "port_hopping": hopping_intervals,
        "host": str(node.get("host") or "").strip(),
    }


def validate_auto_deploy_template(
    node: dict[str, Any], *, template_mode: bool = False
) -> dict[str, Any]:
    """Validate any supported unattended profile and return deployment metadata."""
    if node.get("listen_ip") == "127.0.0.1":
        return validate_nginx_cover_auto_deploy_template(node)
    if node.get("tls") in {2, "2"}:
        return {
            "profile": validate_reality_direct_auto_deploy_template(node),
            "cert_mode": None,
            "xhttp_path": None,
            "cert_file": None,
            "key_file": None,
        }
    return validate_generic_direct_auto_deploy_template(
        node, template_mode=template_mode
    )


def _checked_template(nodes: list[dict[str, Any]], template_id: int) -> dict[str, Any]:
    template = _node_by_id(nodes, "v2node", int(template_id))
    if template is None:
        raise Xiaov2boardError(f"找不到 v2node 模板 #{template_id}")
    tags = _template_tags(template.get("tags"))
    if "template" not in tags or bool(template.get("show", 0)):
        raise Xiaov2boardError("所选节点不是 tags 含 template 且 show=0 的 v2node 模板")
    return template


def get_auto_deploy_template_profile(template_id: int) -> dict[str, Any]:
    """Read and validate one template before any panel or AWS mutation occurs."""
    config = runtime_config()
    with httpx.Client(timeout=15, verify=config.verify_ssl) as client:
        nodes = _with_auth_retry(
            client, config, lambda auth_data: _nodes(client, auth_data, config)
        )
        template = _checked_template(nodes, template_id)
    return validate_auto_deploy_template(template)


def get_auto_deploy_node_profile(node_id: int) -> dict[str, Any]:
    """Read and validate one live v2node without applying template-only rules."""
    config = runtime_config()
    with httpx.Client(timeout=15, verify=config.verify_ssl) as client:
        nodes = _with_auth_retry(
            client, config, lambda auth_data: _nodes(client, auth_data, config)
        )
        node = _node_by_id(nodes, "v2node", int(node_id))
    if node is None:
        raise Xiaov2boardError(f"找不到 v2node 节点 #{node_id}")
    try:
        profile = validate_auto_deploy_template(node)
    except Xiaov2boardError as exc:
        raise Xiaov2boardError(
            f"v2node 节点 #{node_id} 不满足自动部署要求: {exc}"
        ) from exc
    return {**profile, "host": node.get("host")}


def _v2node_ids(nodes: list[dict[str, Any]]) -> set[int]:
    result: set[int] = set()
    for node in nodes:
        if node.get("type") != "v2node":
            continue
        try:
            result.add(int(node.get("id")))
        except (TypeError, ValueError):
            continue
    return result


def create_node_from_template(
    template_id: int,
    *,
    name: str,
    host: str,
    port: int | str | None = None,
    require_auto_deployable: bool = False,
    tls_settings_overrides: dict[str, Any] | None = None,
    group_id: list[int] | None = None,
) -> dict[str, Any]:
    """Create a v2node from a hidden tagged node and reliably discover its new ID."""
    config = runtime_config()
    with httpx.Client(timeout=15, verify=config.verify_ssl) as client:
        before_nodes = _with_auth_retry(
            client, config, lambda auth_data: _nodes(client, auth_data, config)
        )
    template = _checked_template(before_nodes, template_id)
    tags = _template_tags(template.get("tags"))
    deployment: dict[str, Any] | None = None
    if require_auto_deployable:
        deployment = validate_auto_deploy_template(template)

    target_port = port if port is not None else template.get("port")
    try:
        _validate_protocol_port(template.get("protocol"), target_port)
    except Xiaov2boardError as exc:
        raise Xiaov2boardError(f"模板缺少有效的客户端连接端口 port: {exc}") from exc
    fields = {
        field: _without_generated_keys(template[field])
        for field in V2NODE_FIELDS
        if field in template and template[field] is not None
    }
    fields.update(
        {
            "name": name,
            "host": host,
            "port": target_port,
            "tags": [tag for tag in tags if tag != "template"],
        }
    )
    # A template's group_id and trusted_x_forwarded_for are copied verbatim
    # from whatever the template happened to have stored; without an explicit
    # override every deployed node silently inherits them, including stale
    # values left over from editing the template for a different purpose.
    if group_id is not None:
        fields["group_id"] = group_id
    fields = _without_stale_forwarded_for(fields)
    if tls_settings_overrides:
        current_tls = fields.get("tls_settings")
        if not isinstance(current_tls, dict):
            current_tls = {}
        fields["tls_settings"] = {
            **current_tls,
            **tls_settings_overrides,
        }
    before_ids = _v2node_ids(before_nodes)
    created = create_node(**fields)

    try:
        with httpx.Client(timeout=15, verify=config.verify_ssl) as client:
            after_nodes = _with_auth_retry(
                client, config, lambda auth_data: _nodes(client, auth_data, config)
            )
    except Xiaov2boardError as exc:
        raise Xiaov2boardError(
            f"模板节点已提交创建，但读取新节点 ID 失败，未自动绑定: {exc}"
        ) from exc

    candidates = []
    for node in after_nodes:
        try:
            node_id = int(node.get("id"))
        except (TypeError, ValueError):
            continue
        if (
            node.get("type") == "v2node"
            and node_id not in before_ids
            and node.get("name") == name
            and node.get("host") == host
            and str(node.get("port")) == str(fields["port"])
        ):
            candidates.append(node_id)
    if len(candidates) != 1:
        raise Xiaov2boardError(
            "模板节点已提交创建，但无法唯一识别新节点 ID，未自动绑定"
        )
    return {
        **created,
        "id": candidates[0],
        "source_template_id": int(template_id),
        "port": fields["port"],
        "deployment": deployment,
    }


def update_node(node_id: int, **fields: Any) -> dict[str, Any]:
    """Merge top-level fields into a full panel payload.

    A supplied ``tls_settings`` or ``encryption_settings`` mapping is the
    complete desired configuration, not a partial patch: omitted editable
    fields are deleted. Only panel-generated key material is restored from the
    raw node. Callers that update either mapping must therefore send all of its
    editable fields.
    """
    tls_settings_supplied = "tls_settings" in fields
    encryption_settings_supplied = "encryption_settings" in fields
    updates = _prepare_v2node_payload(fields, require_all=False)
    config = runtime_config()
    with httpx.Client(timeout=15, verify=config.verify_ssl) as client:
        nodes = _with_auth_retry(
            client, config, lambda auth_data: _nodes(client, auth_data, config)
        )
        node = _node_by_id(nodes, "v2node", int(node_id))
        if node is None:
            raise Xiaov2boardError(f"找不到 Xiaov2board 节点 v2node#{node_id}")
        original_server_port = node.get("server_port")
        # A malformed stored listener is reported, never repaired by echoing a guess.
        original_port_number = _single_port_number(
            original_server_port, f"面板读回的 v2node#{node_id} server_port"
        )
        if "server_port" in updates:
            # The panel may read ports back as "443" or 443; compare the number,
            # then drop the caller's copy so the save echoes the panel's raw value.
            if updates["server_port"] != original_port_number:
                raise Xiaov2boardError(
                    "内部保护：server_port 必须与面板读回的原值一致"
                )
            updates.pop("server_port")
        payload = _editable_payload(node, node_id)
        original_tls = int(node.get("tls") or 0)
        final_tls = int(updates.get("tls", original_tls) or 0)
        incoming_tls = updates.pop("tls_settings", None)
        incoming_encryption = updates.pop("encryption_settings", None)
        payload.update(updates)
        if original_tls == 2 and final_tls == 2:
            if tls_settings_supplied:
                payload["tls_settings"] = _merge_settings_preserving_generated(
                    node.get("tls_settings"), incoming_tls
                )
        elif original_tls != 2 and final_tls == 2:
            # Entering REALITY: do not carry certificate-mode settings or accept
            # caller-supplied keys. The panel must generate keys for this node.
            payload["tls_settings"] = _without_named_fields(
                incoming_tls, _CERTIFICATE_ONLY_TLS_FIELD_NAMES
            )
        elif original_tls == 2 and final_tls != 2:
            # Leaving REALITY: never leak its authentication/handshake fields
            # into a real-certificate or plaintext configuration.
            payload["tls_settings"] = _without_named_fields(
                incoming_tls, _REALITY_ONLY_TLS_FIELD_NAMES
            )
        elif tls_settings_supplied:
            payload["tls_settings"] = _without_generated_keys(incoming_tls or {})
        if original_tls != final_tls:
            encryption_base = (
                incoming_encryption
                if encryption_settings_supplied
                else node.get("encryption_settings")
            )
            payload["encryption_settings"] = _without_generated_keys(
                encryption_base or {}
            )
        elif original_tls == 2 and encryption_settings_supplied:
            payload["encryption_settings"] = _merge_settings_preserving_generated(
                node.get("encryption_settings"), incoming_encryption
            )
        elif encryption_settings_supplied:
            payload["encryption_settings"] = _without_generated_keys(
                incoming_encryption or {}
            )
        _validate_protocol_port(payload.get("protocol"), payload.get("port"))
        missing = sorted(
            field for field in V2NODE_REQUIRED_FIELDS if payload.get(field) is None
        )
        if missing:
            raise Xiaov2boardError(
                f"更新 v2node 缺少面板必填字段: {', '.join(missing)}"
            )
        if payload.get("server_port") != original_server_port:
            raise Xiaov2boardError(
                "内部保护：server_port 必须与面板读回的原值一致"
            )
        _with_auth_retry(
            client,
            config,
            lambda auth_data: _save_node(
                client, auth_data, config, "v2node", payload
            ),
        )
    xiaov2board_cache.invalidate_nodes()
    return {"updated": True, "type": "v2node", "id": int(node_id)}


def copy_node(node_id: int) -> dict[str, Any]:
    """Copy one unified v2node; the panel creates the clone with show=0."""
    config = runtime_config()
    with httpx.Client(timeout=15, verify=config.verify_ssl) as client:
        def perform(auth_data: str) -> dict[str, Any]:
            try:
                response = client.post(
                    f"{config.base_url}/api/v1/{config.admin_path}/server/v2node/copy",
                    json={"id": int(node_id)},
                    headers={"Authorization": auth_data},
                )
                response.raise_for_status()
                body = response.json()
            except (httpx.HTTPError, ValueError, TypeError) as exc:
                raise Xiaov2boardError(
                    f"复制 Xiaov2board v2node 失败: {_exception_message(exc)}"
                ) from exc
            if body.get("data") is not True:
                raise Xiaov2boardError("Xiaov2board 未确认节点复制")
            return body

        _with_auth_retry(client, config, perform)
    xiaov2board_cache.invalidate_nodes()
    return {"copied": True, "type": "v2node", "source_id": int(node_id)}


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
